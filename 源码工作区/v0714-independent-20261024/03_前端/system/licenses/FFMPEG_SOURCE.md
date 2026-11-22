# FFmpeg 许可与源码获取说明

本安装包通过 Python 包 `imageio-ffmpeg 0.6.0` 内置了一个 FFmpeg 可执行文件，
用于视频解码校验（`ffmpeg -v error -i <file> -map 0:v:0 -f null -`）。
该二进制与本项目相互独立，只以子进程方式调用，不进行链接或修改。

## 二进制信息

| 项目 | 值 |
| --- | --- |
| 文件名 | `ffmpeg-win-x86_64-v7.1.exe` |
| 来源包 | `imageio-ffmpeg==0.6.0`（PEP 517 wheel 内置，来自 gyan.dev） |
| 版本 | `ffmpeg version 7.1-essentials_build-www.gyan.dev` |
| 大小（解包后） | 87,638,016 字节（约 83.6 MiB） |
| SHA-256 | `2ce797a0f88d7f067180338fb227f7b1928ea727bd9a4d7a1d022f7c52af71a3` |
| 是否修改 | 否（原样分发；仅 PyInstaller 打包/解包，字节内容不变） |
| 运行方式 | StudyCheck 运行时从自身 onefile 包内解出到临时目录后以独立子进程调用 |

## 许可证

该构建包含 `--enable-gpl --enable-version3`，因此按 **GNU General Public License
version 3（GPLv3）** 分发。完整许可文本见同目录 `FFMPEG_LICENSE.txt`
（GNU 官方文本，https://www.gnu.org/licenses/gpl-3.0.txt ）。

构建时使用的完整 `configuration` 行（`ffmpeg -version` 实测输出）：

```text
--enable-gpl --enable-version3 --enable-static --disable-w32threads
--disable-autodetect --enable-fontconfig --enable-iconv --enable-gnutls
--enable-libxml2 --enable-gmp --enable-bzlib --enable-lzma --enable-zlib
--enable-libsrt --enable-libssh --enable-libzmq --enable-avisynth --enable-sdl2
--enable-libwebp --enable-libx264 --enable-libx265 --enable-libxvid
--enable-libaom --enable-libopenjpeg --enable-libvpx --enable-mediafoundation
--enable-libass --enable-libfreetype --enable-libfribidi --enable-libharfbuzz
--enable-libvidstab --enable-libvmaf --enable-libzimg --enable-amf
--enable-cuda-llvm --enable-cuvid --enable-dxva2 --enable-d3d11va --enable-d3d12va
--enable-ffnvcodec --enable-libvpl --enable-nvdec --enable-nvenc --enable-vaapi
--enable-libgme --enable-libopenmpt --enable-libopencore-amrwb --enable-libmp3lame
--enable-libtheora --enable-libvo-amrwbenc --enable-libgsm --enable-libopencore-amrnb
--enable-libopus --enable-libspeex --enable-libvorbis --enable-librubberband
```

## 获取对应源码

按 GPLv3 第 6 条，本安装包提供对应源码的获取方式：

- FFmpeg 7.1 官方源码：https://ffmpeg.org/releases/ffmpeg-7.1.tar.xz
- 构建来源（gyan.dev essentials build 说明与源码/构建脚本入口）：
  https://www.gyan.dev/ffmpeg/builds/
- FFmpeg 项目主页与许可说明：https://ffmpeg.org/ 、
  https://github.com/FFmpeg/FFmpeg/blob/master/LICENSE.md

**书面 offer**：自本版本发布之日起 3 年内，任何收到本安装包的个人或组织均可通过
项目 issue 渠道 https://github.com/minghaohong/StudyCheck/issues
提出申请，我们将免费提供上述 FFmpeg 二进制对应的完整源码（含构建脚本与
采用的编译选项），或提供可公开访问的等价源码下载地址。

## 说明

- FFmpeg 以独立可执行文件形式聚合分发，不是 StudyCheck 的链接库；
  StudyCheck 自身代码的许可状态不因本文件改变。
- 本目录同时提供 `THIRD_PARTY_LICENSES.md`，列出安装包内其他第三方组件及许可。
