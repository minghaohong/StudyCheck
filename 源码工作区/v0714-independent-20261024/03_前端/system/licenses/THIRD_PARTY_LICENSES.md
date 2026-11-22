# StudyCheck 第三方许可清单（THIRD PARTY LICENSES）

本安装包（StudyCheck）随附以下第三方组件。各组件的许可文本见本目录
`third_party\`，或已随组件本体位于包内路径中（见“文本位置”列）。

> 说明：本清单覆盖发布必需的主要组件；Node.js 运行时、Playwright 浏览器驱动等
> 大型组件的完整许可文本已在包内随附（见路径），不再重复复制全文。

| 组件 | 版本 | 许可证 | 版权行 | 文本位置 |
| --- | --- | --- | --- | --- |
| Playwright（Python） | 1.63.0 | Apache-2.0 | Copyright (c) Microsoft Corporation | `third_party\PLAYWRIGHT_LICENSE.txt`（11,399 B） |
| Playwright 驱动（含内置 Node.js） | 1.63.0 | Apache-2.0 + 其内含组件的许可 | Copyright (c) Microsoft Corporation；Node.js: Copyright Node.js contributors | 包内 `playwright\driver\LICENSE`（160,555 B）、`playwright\driver\package\ThirdPartyNotices.txt`；安装后随 `system\StudyCheck.exe` |
| greenlet | 3.5.6 | MIT + Python Software Foundation License | Copyright (c) Armin Rigo, Christian Tismer and contributors；部分文件 derived from Stackless Python | `third_party\GREENLET_LICENSE.txt`（LICENSE + LICENSE.PSF） |
| requests | 2.34.2 | Apache-2.0 | Copyright 2019 Kenneth Reitz | `third_party\REQUESTS_LICENSE.txt`（LICENSE + NOTICE） |
| urllib3 | 2.x（随 requests） | MIT | Copyright (c) 2008-2020 Andrey Petrov and contributors | 传递依赖；文本可经 https://github.com/urllib3/urllib3/blob/main/LICENSE 获取 |
| yt-dlp | 2026.8.19 | Unlicense（公共领域奉献） | yt-dlp contributors | `third_party\YTDLP_LICENSE.txt`（1,211 B）；包内 `yt_dlp-2026.8.19.dist-info\licenses\LICENSE` |
| imageio-ffmpeg（Python 包） | 0.6.0 | BSD-2-Clause | Copyright (c) 2019-2025, imageio | `third_party\IMAGEIO_FFMPEG_LICENSE.txt`（1,317 B） |
| FFmpeg 可执行文件（imageio-ffmpeg 内置） | 7.1-essentials_build（gyan.dev） | **GPLv3** | Copyright (c) 2000-2024 the FFmpeg developers | `FFMPEG_LICENSE.txt`（35,149 B）+ `FFMPEG_SOURCE.md` |
| jiji262/douyin-downloader（内置插件） | 项目内置版本 | MIT | Copyright (c) 2026 jiji262 | `third_party\DOUYIN_DOWNLOADER_LICENSE.txt`（1,085 B）；包内 `system\vendor\douyin-downloader\LICENSE` |
| Node.js（便携运行时） | 24.21.0 | MIT | Copyright Node.js contributors | 包内 `system\runtime\node\LICENSE`（160,555 B） |
| npm（随 Node.js） | 随 Node.js | Artistic-2.0 等 | Copyright npm contributors | 包内 `system\runtime\node\node_modules\npm\LICENSE` |
| pywebview | 6.2.1 | BSD-3-Clause | Copyright (c) 2014 Roman Sirokov | 包内 `pywebview-6.2.1.dist-info\licenses\LICENSE`（随 `system\StudyCheck.exe`） |
| certifi（CA 证书包） | 随依赖 | MPL-2.0 | Copyright (c) Kenneth Reitz / certifi contributors | 传递依赖；文本可经 https://github.com/certifi/python-certifi/blob/master/LICENSE 获取 |
| aiohttp / aiofiles / aiosqlite / charset-normalizer / gmssl / pycryptodomex 等 | 随依赖 | Apache-2.0 / MIT 等 | 各项目版权行 | 文本随 Python 打包依赖，必要时可由发布方按同一 issue 渠道提供 |

## 补充说明

- 本安装包为 PyInstaller onefile 形式；上表“包内”路径指 StudyCheck 解包后的
  内部归档路径（运行时会解出到临时目录），外部文件位于安装目录 `system\` 下。
- 许可证全文按各项目随包/官方文本原样收录，未做修改。
- 为便于按文件核验，本目录根下同时提供与 `third_party\` 内容一致的平铺副本
  `LICENSE_*.txt`（含 `LICENSE_nodejs.txt`）；两处文本逐字节相同，任取其一即可。
- 若需某组件未随附全文的许可文本，可通过
  https://github.com/minghaohong/StudyCheck/issues 索取。
- FFmpeg 为 GPLv3 构建。其源码获取方式、书面 offer 与构建配置见
  `FFMPEG_SOURCE.md`。
