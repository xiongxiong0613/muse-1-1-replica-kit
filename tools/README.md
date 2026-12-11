# tools /

## replica_probe.py — 原片取证探针

把一条参考视频的硬数据一次量出来，替代凭肉眼估时长、靠耳朵猜节拍。

### 依赖

- Python 3.8+（只用标准库）
- ffmpeg / ffprobe（Mac：`brew install ffmpeg`；Ubuntu/Debian：`apt install ffmpeg`）

不联网，不调用任何 API。

### 用法

```bash
python3 tools/replica_probe.py 原片.mp4
python3 tools/replica_probe.py 原片.mp4 --out ./probe_out
python3 tools/replica_probe.py 原片.mp4 --scene 0.35   # 切镜检测更敏感
```

### 输出（都在 `--out` 目录，默认 `./probe_out`）

| 文件 | 用途 |
|---|---|
| `first_frame_clean.png` | 第 0 秒首帧，图生视频的第 0 帧就用它 |
| `contact_sheet.jpg` | 每秒 2 帧的 4x3 抽帧拼图 |
| `grid_0000.jpg` / `grid_XXXX.jpg` | 0 秒与中点时刻叠加 10% 网格的关键帧，直接读头顶/眼线坐标 |
| `audio_16k.wav` | 16k 单声道音轨（原片有音轨时） |
| `probe_report.md` | 人读的取证报告：硬数据、警告、分段建议、下一步 |
| `probe_report.json` | 机器读的同一份数据 |

### 报告里有什么

- **硬数据**：画幅、帧率、精确时长、编码、有无音轨
- **警告**：原片文件名含中文（传 Muse 会报 400）、第 0 秒疑似黑屏、原片无音轨
- **音频能量峰值**：峰值时刻列表；间隔稳定时估算 BPM（仅供参考，以实听为准）
- **切镜点与分段建议**：优先在切镜点切，每段 ≤ 10 秒；单镜长片均分；
  第 2 段起拿上段末帧接续，「主体与穿搭锁定」段落逐字复用

### 实测

在一条 15.046 秒、656×1152、24fps 的实拍复刻样本上跑过：
画幅/帧率/时长全部量对，建议拆 2 段（0.00–7.53 秒、7.53–15.05 秒），
音频峰值与接触表、网格图全部正常出齐。
