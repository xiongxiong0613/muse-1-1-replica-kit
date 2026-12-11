#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
replica_probe.py — Muse 1:1 复刻探针

把一条参考视频的“硬数据”一次量出来，替代凭肉眼估时长、靠耳朵猜节拍：
画幅、帧率、精确时长、首帧、接触表、10% 网格关键帧、16k 音轨、
音频能量峰值（卡点参考）、切镜点与分段建议。

只需要本机装了 ffmpeg / ffprobe（https://ffmpeg.org），纯 Python 标准库，不联网。

用法：
    python3 tools/replica_probe.py 原片.mp4
    python3 tools/replica_probe.py 原片.mp4 --out ./probe_out
    python3 tools/replica_probe.py 原片.mp4 --scene 0.35

输出（都在 --out 目录里，文件名全部纯 ASCII，避免 Muse 上传报 400）：
    first_frame_clean.png   第 0 秒首帧（图生视频的第 0 帧就用它）
    contact_sheet.jpg       每秒 2 帧的 4x3 抽帧拼图
    grid_0000.jpg           第 0 秒叠加 10% 网格的关键帧
    grid_0050.jpg           中点时刻叠加 10% 网格的关键帧
    audio_16k.wav           16k 单声道音轨
    probe_report.md         人读的取证报告（含分段建议与下一步）
    probe_report.json       机器读的同一份数据

方法来源：LiEvancool《用 Muse 1:1 复刻爆款视频｜实拆 10 条案例，4 步法与 5 个硬坑》
见 README.md「来源与致谢」。
"""

import argparse
import json
import math
import re
import struct
import subprocess
import sys
import wave
from pathlib import Path

VERSION = "1.0.0"


def run(cmd, check=True):
    """跑一条命令，返回 (returncode, stdout, stderr)。"""
    p = subprocess.run(cmd, capture_output=True, text=True)
    if check and p.returncode != 0:
        raise RuntimeError(
            "命令失败（exit %d）：%s\n%s" % (p.returncode, " ".join(cmd), p.stderr.strip())
        )
    return p.returncode, p.stdout, p.stderr


def which(tool):
    rc, out, _ = run(["which", tool], check=False)
    return rc == 0 and out.strip() != ""


def parse_fps(text):
    try:
        num, den = text.split("/")
        return float(num) / float(den)
    except Exception:
        try:
            return float(text)
        except Exception:
            return 0.0


def ffprobe_info(path):
    _, out, _ = run([
        "ffprobe", "-v", "error",
        "-select_streams", "v:0",
        "-show_entries", "stream=width,height,r_frame_rate,codec_name",
        "-show_entries", "format=duration",
        "-of", "json", str(path),
    ])
    data = json.loads(out)
    stream = data["streams"][0]
    fmt = data["format"]
    _, out_a, _ = run([
        "ffprobe", "-v", "error",
        "-select_streams", "a:0",
        "-show_entries", "stream=codec_name",
        "-of", "json", str(path),
    ], check=False)
    has_audio = False
    try:
        has_audio = len(json.loads(out_a)["streams"]) > 0
    except Exception:
        has_audio = False
    return {
        "width": int(stream["width"]),
        "height": int(stream["height"]),
        "fps": round(parse_fps(stream["r_frame_rate"]), 3),
        "codec": stream.get("codec_name", "?"),
        "duration": round(float(fmt["duration"]), 3),
        "has_audio": has_audio,
    }


def frame_brightness(path):
    """第 0 秒帧的平均亮度（signalstats YAVG）。<16 大概率是黑屏帧。"""
    _, _, err = run([
        "ffmpeg", "-v", "info", "-i", str(path),
        "-vf", "select='eq(n,0)',signalstats",
        "-frames:v", "1", "-f", "null", "-",
    ], check=False)
    m = re.search(r"YAVG=([0-9.]+)", err)
    return float(m.group(1)) if m else None


def extract_first_frame(path, out):
    run(["ffmpeg", "-y", "-v", "error", "-ss", "0", "-i", str(path),
         "-frames:v", "1", str(out)])


def contact_sheet(path, out):
    run(["ffmpeg", "-y", "-v", "error", "-i", str(path),
         "-vf", "fps=2,scale=360:-1,tile=4x3",
         "-frames:v", "1", str(out)])


def grid_frame(path, t, out):
    run(["ffmpeg", "-y", "-v", "error", "-ss", str(t), "-i", str(path),
         "-vf", "drawgrid=x=0:y=0:w=iw/10:h=ih/10:t=2:color=white@0.6",
         "-frames:v", "1", str(out)])


def extract_audio(path, out):
    run(["ffmpeg", "-y", "-v", "error", "-i", str(path),
         "-vn", "-ac", "1", "-ar", "16000", str(out)])


def audio_peaks(wav_path, window=0.25):
    """读 16k 单声道 WAV，返回每 0.25 秒窗口的 RMS 能量峰值（时间戳列表）。

    只做能量包络找峰，不做乐理分析；峰值间隔稳定时才估算 BPM。
    """
    with wave.open(str(wav_path), "rb") as w:
        n_channels = w.getnchannels()
        sampwidth = w.getsampwidth()
        framerate = w.getframerate()
        n_frames = w.getnframes()
        raw = w.readframes(n_frames)
    if sampwidth != 2:
        return [], None
    total = len(raw) // 2
    samples = struct.unpack("<%dh" % total, raw[: total * 2])
    win = max(1, int(framerate * window))
    rms = []
    for i in range(0, total, win):
        chunk = samples[i:i + win]
        if not chunk:
            break
        mean_sq = sum(s * s for s in chunk) / len(chunk)
        rms.append(math.sqrt(mean_sq))
    if not rms:
        return [], None
    peak_level = max(rms)
    if peak_level <= 0:
        return [], None
    # 局部极大 + 高于 30% 峰值，才算一个能量峰
    peaks = []
    for i in range(1, len(rms) - 1):
        if rms[i] >= rms[i - 1] and rms[i] >= rms[i + 1] and rms[i] > 0.3 * peak_level:
            peaks.append((round(i * window, 2), round(rms[i] / peak_level, 2)))
    # 只要最强的 8 个，按时间排序
    peaks = sorted(sorted(peaks, key=lambda p: -p[1])[:8])
    bpm = None
    if len(peaks) >= 3:
        gaps = [round(peaks[i + 1][0] - peaks[i][0], 2) for i in range(len(peaks) - 1)]
        gaps = [g for g in gaps if g > 0]
        if gaps:
            gaps_sorted = sorted(gaps)
            med = gaps_sorted[len(gaps_sorted) // 2]
            mean = sum(gaps) / len(gaps)
            spread = (max(gaps) - min(gaps)) / mean if mean else 1
            if 0.3 <= med <= 1.0 and spread < 0.35:
                bpm = round(60.0 / med)
    return peaks, bpm


def scene_cuts(path, threshold=0.4):
    """用 ffmpeg scene 检测找切镜点，返回时间戳列表（秒）。"""
    _, _, err = run([
        "ffmpeg", "-v", "info", "-i", str(path),
        "-vf", "select='gt(scene,%.2f)',showinfo" % threshold,
        "-f", "null", "-",
    ], check=False)
    times = sorted({round(float(t), 2) for t in re.findall(r"pts_time:([0-9.]+)", err)})
    return [t for t in times if t > 0.15]


def segment_plan(duration, cuts):
    """分段建议：优先在切镜点切，每段 <= 10 秒（Muse 单段硬顶）。"""
    if duration <= 10.0:
        return [{"start": 0.0, "end": round(duration, 2), "seconds": round(duration, 2)}]
    bounds = [0.0] + [c for c in cuts if 0.5 < c < duration - 0.5] + [round(duration, 2)]
    segments = []
    start = 0.0
    for b in bounds[1:]:
        if b - start > 10.0:
            # 两个切点之间超过 10 秒：均分
            n = math.ceil((b - start) / 10.0)
            step = (b - start) / n
            for i in range(n):
                s = round(start + i * step, 2)
                e = round(start + (i + 1) * step, 2)
                segments.append({"start": s, "end": e, "seconds": round(e - s, 2)})
        else:
            segments.append({"start": round(start, 2), "end": round(b, 2),
                             "seconds": round(b - start, 2)})
        start = b
    return segments


def main():
    ap = argparse.ArgumentParser(description="Muse 1:1 复刻探针：量出原片硬数据")
    ap.add_argument("video", help="原片 MP4 路径（建议纯英文文件名）")
    ap.add_argument("--out", default="probe_out", help="输出目录（默认 ./probe_out）")
    ap.add_argument("--scene", type=float, default=0.4,
                    help="切镜检测阈值 0-1，越小越敏感（默认 0.4）")
    args = ap.parse_args()

    video = Path(args.video)
    if not video.exists():
        print("找不到文件：%s" % video, file=sys.stderr)
        return 1
    for tool in ("ffmpeg", "ffprobe"):
        if not which(tool):
            print("本机没有 %s：先装 ffmpeg（Mac: brew install ffmpeg；Ubuntu: apt install ffmpeg）"
                  % tool, file=sys.stderr)
            return 2

    outdir = Path(args.out)
    outdir.mkdir(parents=True, exist_ok=True)

    warnings = []
    if re.search(r"[^\x00-\x7F]", video.name):
        warnings.append("原片文件名含非 ASCII 字符（中文等）：传给 Muse 前先改成纯英文名，"
                        "否则首帧上传会直接报 HTTP 400。")

    info = ffprobe_info(video)
    duration = info["duration"]
    mid = round(duration / 2, 2)

    first_frame = outdir / "first_frame_clean.png"
    extract_first_frame(video, first_frame)
    bright = frame_brightness(video)
    if bright is not None and bright < 16:
        warnings.append("第 0 秒帧平均亮度 %.1f，很可能是黑屏：换一帧清晰的当首帧，"
                        "别直接用第 0 秒。" % bright)

    sheet = outdir / "contact_sheet.jpg"
    contact_sheet(video, sheet)

    grid0 = outdir / "grid_0000.jpg"
    grid_mid = outdir / ("grid_%04d.jpg" % int(mid * 100))
    grid_frame(video, 0, grid0)
    grid_frame(video, mid, grid_mid)

    audio = outdir / "audio_16k.wav"
    peaks, bpm = [], None
    if info["has_audio"]:
        extract_audio(video, audio)
        peaks, bpm = audio_peaks(audio)
    else:
        warnings.append("原片没有音轨：提示词里也要显式写清底噪/无配乐，别留空让模型随机配。")

    cuts = scene_cuts(video, args.scene)
    segments = segment_plan(duration, cuts)

    report = {
        "version": VERSION,
        "video": str(video),
        "width": info["width"],
        "height": info["height"],
        "fps": info["fps"],
        "codec": info["codec"],
        "duration": duration,
        "has_audio": info["has_audio"],
        "first_frame_brightness": bright,
        "audio_peaks": [{"time": t, "level": lv} for t, lv in peaks],
        "estimated_bpm": bpm,
        "scene_cuts": cuts,
        "segments": segments,
        "warnings": warnings,
        "files": {
            "first_frame": str(first_frame),
            "contact_sheet": str(sheet),
            "grid_0s": str(grid0),
            "grid_mid": str(grid_mid),
            "audio": str(audio) if info["has_audio"] else None,
        },
    }
    (outdir / "probe_report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    lines = []
    lines.append("# 原片取证报告 — %s" % video.name)
    lines.append("")
    lines.append("## 硬数据")
    lines.append("")
    lines.append("| 项目 | 实测值 |")
    lines.append("|---|---|")
    lines.append("| 画幅 | %d×%d |" % (info["width"], info["height"]))
    lines.append("| 帧率 | %s fps |" % info["fps"])
    lines.append("| 精确时长 | %s 秒 |" % duration)
    lines.append("| 编码 | %s |" % info["codec"])
    lines.append("| 音轨 | %s |" % ("有" if info["has_audio"] else "无"))
    lines.append("| Muse 原生上限 | 720p / 24fps，单段 ≤ 10 秒 |")
    lines.append("")
    if warnings:
        lines.append("## ⚠️ 先处理")
        lines.append("")
        for w in warnings:
            lines.append("- %s" % w)
        lines.append("")
    lines.append("## 取证文件")
    lines.append("")
    lines.append("- 首帧：`first_frame_clean.png`（图生视频第 0 帧就用它；先肉眼确认没水印、没贴纸、没眨眼、没运动糊）")
    lines.append("- 接触表：`contact_sheet.jpg`（每秒 2 帧，对动作和切点）")
    lines.append("- 10%% 网格关键帧：`grid_0000.jpg`（0 秒）、`%s`（%s 秒）——每格 10%%，直接读头顶/眼线坐标写进提示词" % (grid_mid.name, mid))
    if info["has_audio"]:
        lines.append("- 音轨：`audio_16k.wav`")
    lines.append("")
    if peaks:
        lines.append("## 音频能量峰值（卡点参考）")
        lines.append("")
        lines.append("峰值时刻（秒）：%s" % "、".join(str(t) for t, _ in peaks))
        if bpm:
            lines.append("估算节拍：约 %d BPM（按峰值间隔估算，仅供参考，以实听为准）" % bpm)
        else:
            lines.append("峰值间隔不规律，未估算 BPM；以实听为准。")
        lines.append("")
    lines.append("## 切镜点与分段建议")
    lines.append("")
    if cuts:
        lines.append("检测到的切镜点（秒）：%s" % "、".join(str(c) for c in cuts))
    else:
        lines.append("未检测到明显切镜点，判定为一镜到底。")
    lines.append("")
    if len(segments) == 1:
        lines.append("单段交付：0.00–%s 秒（%s 秒），不用拆。" % (segments[0]["end"], segments[0]["seconds"]))
    else:
        lines.append("原片超 10 秒，按切点拆成 %d 段（每段 ≤ 10 秒）：%s"
                     % (len(segments),
                        "；".join("%.2f–%.2f 秒" % (s["start"], s["end"]) for s in segments)))
        lines.append("第 2 段起拿上段生成的末帧接续，「主体与穿搭锁定」段落逐字复用。")
    lines.append("")
    lines.append("## 下一步")
    lines.append("")
    lines.append("1. 读接触表和网格图，确认坐标、瑕疵、动作先后。")
    lines.append("2. 按画面挑档位：近景特写填 `templates/micro-physiology.md`（微生理档），"
                 "全身舞/多镜/分段填 `templates/strong-verb.md`（强动词档）。")
    lines.append("3. 进 Muse 生成；偏差用 `templates/agent-rework.md` 定向返工，别推倒重写。")
    (outdir / "probe_report.md").write_text("\n".join(lines), encoding="utf-8")

    print("取证完成：%s" % outdir)
    print("画幅 %dx%d，%s fps，精确 %s 秒，%s"
          % (info["width"], info["height"], info["fps"], duration,
             "单段交付" if len(segments) == 1 else "建议拆 %d 段" % len(segments)))
    if bpm:
        print("估算节拍约 %d BPM" % bpm)
    for w in warnings:
        print("注意：%s" % w)
    return 0


if __name__ == "__main__":
    sys.exit(main())
