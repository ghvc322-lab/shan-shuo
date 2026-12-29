# 闪说语音（ShanShuo）

> 即点即用、说完自动把文字打进当前对话框的 Windows 本地离线语音输入工具。

基于 **SenseVoice Small（int8）** 与 **Silero VAD**，配合 **PySide6 悬浮胶囊界面** 与 **Win32 原生输入注入**。无需联网、无需 API Key，按下快捷键说话，停顿一下文字就自动出现在光标处。

## ✨ 核心特点

- **极快响应**：本地 ONNX 推理，模型常驻内存并预热，实测单句识别耗时约 **0.25 ~ 0.5 秒**。
- **不抢光标焦点**：悬浮窗使用 `WS_EX_NOACTIVATE` 与 `WindowDoesNotAcceptFocus`，点击悬浮条上的麦克风按钮不会把焦点从当前输入框夺走。
- **自动上屏**：默认使用 `SendInput(KEYEVENTF_UNICODE)` 直接把文字送进当前前台窗口，**不占用剪贴板**；也可切换为剪贴板粘贴模式（粘贴后自动恢复原剪贴板内容）。
- **停顿自动结束（VAD）**：内置 Silero VAD 检测说话起止，说完停顿约 0.8 秒自动结束并识别，无需点第二次。
- **连续听写模式**：说一句停一下自动打一句，边说边识别，长段落输入不用反复按键。
- **随时取消**：录音过程中按 `Esc` 取消本次识别，文字不会误上屏。
- **离线隐私**：所有语音均在本机处理，不上传任何服务器。

## ⌨️ 默认快捷键

| 操作 | 快捷键 |
| --- | --- |
| 开始 / 停止说话 | `Alt+V`（可在设置中自定义）或 `F8` |
| 取消本次录音（不上屏） | `Esc`（仅在录音期间生效） |

## 🚀 使用方式

### 方式一：直接下载打包好的便携版（推荐）
1. 打开本仓库的 **[Releases 下载页](https://github.com/ghvc322-lab/shan-shuo/releases/latest)**；
2. 下载 Assets 里的 **`shan-shuo-windows-portable.zip`**（已内置离线模型，无需安装 Python）；
3. 完整解压到任意目录，双击里面的 **`闪说.exe`** 即可使用（请保持 `models` 文件夹与 exe 同级）。

也可以在 **Actions → Build Windows EXE** 手动触发一次云端构建，在该次运行的 Artifacts 里下载同名压缩包；或本地自行打包（见下方「本地开发与打包」）。

### 方式二：从源码运行
环境要求：**Windows 10 / 11**、**Python 3.10 ~ 3.13（64 位，推荐 3.12/3.13）**。

```bash
# 1. 创建虚拟环境
python -m venv .venv
.venv\Scripts\activate

# 2. 安装依赖
pip install -r requirements.txt -i https://pypi.tuna.tsinghua.edu.cn/simple

# 3. 下载离线模型到 models/ 目录（约 245 MB）
python scripts/download_models.py

# 4. 启动软件
python src/main.py
```

## 📦 本地打包成 EXE

确保已安装开发依赖并下载好模型：

```bash
pip install -r requirements-dev.txt -i https://pypi.tuna.tsinghua.edu.cn/simple
python scripts/build.py
```

脚本会自动：
1. 生成应用图标 `app.ico`（纯代码绘制，无需二进制素材文件）；
2. 使用 PyInstaller 打包为目录版 `dist/闪说/闪说.exe`（目录版启动比单文件自解压版更快）；
3. 将 `models/` 模型目录与 `使用说明.txt` 复制到 exe 同级目录。

## 📂 项目结构

```
shan-shuo/
├── src/
│   ├── main.py        # 程序入口、控制器、系统托盘、状态与配置管理
│   ├── engine.py      # SenseVoice 推理线程、麦克风采集、Silero VAD 断句与清洗
│   ├── ui.py          # 深色毛玻璃悬浮胶囊（不抢焦点、律动条、右键菜单）
│   ├── dialogs.py     # 设置面板（快捷键捕获/麦克风测试）与识别历史窗口
│   └── win_utils.py   # Win32 原生封装：SendInput 文字注入、剪贴板、RegisterHotKey 等
├── scripts/
│   ├── download_models.py  # 自动下载 SenseVoice 与 Silero VAD 模型（支持镜像切换）
│   ├── make_icon.py        # 代码绘制应用图标并导出 .ico
│   └── build.py            # PyInstaller 一键打包脚本
├── .github/workflows/
│   └── build-windows.yml   # GitHub Actions 云端自动构建并发布 Release
├── requirements.txt
├── requirements-dev.txt
├── 使用说明.txt
└── README.md
```

## ⚙️ 工作原理简述

1. **音频采集与分段**：`sounddevice` 以 16kHz 单声道采集麦克风 PCM；`Segmenter` 按 VAD 窗口逐帧喂入 Silero VAD，维护前导缓冲（防止句首被截断），当尾部静音超过设定阈值时切出完整语音段送入识别队列；录音过程中同步裁剪首尾静音，既加快推理又减少纯噪声误识别。
2. **推理与上屏**：后台单工作线程顺序消费识别队列（保证连续模式下句子严格按说话顺序上屏），SenseVoice 自带标点与 ITN（逆文本规范化），可选过滤语气表情符号或去掉标点。
3. **文字注入保护**：注入前检查当前前台窗口进程 PID，如果当前焦点在本软件自身窗口（如设置页）内，则自动复制到剪贴板而不乱打字，避免文字误入设置输入框。
4. **全局热键**：使用 Win32 `RegisterHotKey` + `MOD_NOREPEAT` 配合独立消息循环线程实现，按住快捷键不会重复触发；录音期间动态注册 `Esc` 取消键。

## ❓ 常见问题

- **说话没反应 / 提示“没听到说话声”**
  1. 检查耳机上的物理静音开关或线控静音键是否打开；
  2. 打开设置 →「麦克风」下拉框切换另一个设备 → 点「测试麦克风」，对着说话看绿条是否跳动。
- **往以管理员身份运行的程序（如部分游戏、任务管理器）里打字失败**
  Windows UIPI 权限隔离会拦截普通权限进程的模拟输入。可右键「以管理员身份运行」闪说语音，或临时改用剪贴板粘贴试试。
- **模型下载慢 / 下载失败**
  `scripts/download_models.py` 默认自动在 `hf-mirror.com` 与 `huggingface.co` 之间尝试备用源，也可手动指定：
  `python scripts/download_models.py --base-url https://hf-mirror.com`

## 模型与第三方组件说明

- 识别模型：`csukuangfj/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17`（SenseVoice Small int8，基于 FunAudioLLM/SenseVoice）
- 语音活动检测：`mgonzs13/silero-vad-onnx`（Silero VAD）
- 推理运行时：`sherpa-onnx`（k2-fsa 开源项目，基于 ONNX Runtime）
