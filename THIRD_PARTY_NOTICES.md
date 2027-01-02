# 第三方许可

本项目使用 [Agent Template Kits](https://github.com/Treasoni/Agent-Template-Kits/tree/52bc9e311e5eb9e9c2e55ba8b881e4569a2e3e03) 生成协作配置。随附的 tomli 保留[独立许可](.ai/scripts/_vendor/tomli/LICENSE)。

## Agent Template Kits

MIT License

Copyright (c) 2026 Treasoni

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.


## Three.js

户型实时预览使用 [Three.js](https://github.com/mrdoob/three) 和随库提供的控制器、几何体与 SVG 渲染器。生产构建的 `licenses.md` 包含完整 MIT 许可及版权声明。

Copyright © 2010-2025 three.js authors

## Radix UI、Radix Colors 与 Floating UI

前端使用 [Radix Primitives](https://github.com/radix-ui/primitives)、[Radix Colors](https://github.com/radix-ui/colors) 和 [Floating UI](https://github.com/floating-ui/floating-ui)。生产构建附带 `licenses.md`，列出打包依赖及许可。

MIT License

Copyright (c) 2022 WorkOS

Copyright (c) 2021 Radix

Copyright (c) 2021-present Floating UI contributors

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.

## 中枢公网连接

中枢镜像随附 [frp v0.73.0](https://github.com/fatedier/frp/releases/tag/v0.73.0) 的官方 frpc 客户端，使用 Apache License 2.0。镜像中保留完整许可文件 `/opt/product/LICENSE.frp`。

## 影视墙配套组件

[PanSou](https://github.com/fish2018/pansou) 由固定源码 221665fb 构建，监听地址改为容器内回环，搜索进程默认关闭。使用前请阅读上游的学习研究和非营利使用说明。许可全文在影视镜像内 /opt/search/LICENSE.pansou。

构建影视镜像时还会安装 smbprotocol 和 Debian 提供的 FFmpeg。相关许可见 Python 包的 `dist-info/licenses` 目录及镜像中的 `/usr/share/doc/ffmpeg/copyright`。用 `dpkg-query -W ffmpeg` 核对镜像内的具体版本，可在 [Debian 源码包目录](https://deb.debian.org/debian/pool/main/f/ffmpeg/) 或[历史版本归档](https://snapshot.debian.org/package/ffmpeg/) 查找对应源码和补丁。

[fnOS CLI 与 Skill](https://github.com/fnnas-labs/fnos-cli-skill) 的[上游许可](https://github.com/fnnas-labs/fnos-cli-skill/blob/main/LICENSE)为 MIT。影视墙成品镜像和启用该组件的源码构建从上游下载并校验官方 v0.9.0 命令行程序和同版本 Skill 参考文件（含许可证）。智能家居成品镜像不包含 CLI。独立诊断工具只调用本机已有的程序。NAS 和应用服务需要另行授权。

### fnOS CLI

MIT License

Copyright (c) 2026 Guangzhou TR Intelligent Manufacturing Technology Co., Ltd.

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.

## qrypt

夸克本机连接参考 [qrypt 的扫码流程与账号校验](https://github.com/yinzhenyu-su/qrypt/blob/a6583dd506043ef9c6168f9c9a4e2d3f0868042e/pkg/drivers/quark/login.go)，使用本项目的 Python 客户端实现。

MIT License

Copyright (c) 2026 yinzhenyu

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.

## Radix Themes

影视墙使用 [Radix Themes](https://github.com/radix-ui/themes) 的主题和交互组件。

MIT License

Copyright (c) 2023 WorkOS

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.

## TMDB

可选的影片资料、评分和图片来自 [TMDB](https://www.themoviedb.org/)。页面“关于与数据来源”使用其[官方标志](https://www.themoviedb.org/about/logos-attribution)。使用前请查阅 [TMDB API 说明](https://developer.themoviedb.org/docs/faq)。

This product uses the TMDB API but is not endorsed or certified by TMDB.

未启用 TMDB 时，页面展示虚构片目及为本项目生成的原创示例图（tide、orbit、autumn 和 films 四个 WebP 文件）。

## hls.js

在缺少原生 HLS 支持的浏览器中，按需加载 [hls.js](https://github.com/video-dev/hls.js) 播放所选媒体。下文为该包附带的许可声明，完整条款见 [Apache License 2.0](https://www.apache.org/licenses/LICENSE-2.0)。

Copyright (c) 2017 Dailymotion (http://www.dailymotion.com)

Licensed under the Apache License, Version 2.0 (the "License");
you may not use this file except in compliance with the License.
You may obtain a copy of the License at

    http://www.apache.org/licenses/LICENSE-2.0

Unless required by applicable law or agreed to in writing, software
distributed under the License is distributed on an "AS IS" BASIS,
WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
See the License for the specific language governing permissions and
limitations under the License.

src/remux/mp4-generator.js and src/demux/exp-golomb.ts implementation in this project
are derived from the HLS library for video.js (https://github.com/videojs/videojs-contrib-hls)

That work is also covered by the Apache 2 License, following copyright:
Copyright (c) 2013-2015 Brightcove


THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN
THE SOFTWARE.

## Home 手机端

Android 内测包使用下列 Apache License 2.0 组件，许可全文见 [Apache License 2.0](apps/mobile/android/LICENSE-Apache-2.0.txt)。构建时将许可与本说明放入安装包的 assets 目录。

- [ZXing Core 3.5.4](https://github.com/zxing/zxing) 负责在手机本地识别二维码。Copyright ZXing authors.
- [OkHttp 4.12.0](https://github.com/square/okhttp) 和 [Okio 3.6.0](https://github.com/square/okio) 负责中枢的网络请求。Copyright Square, Inc.
- [Kotlin 标准库 1.9.25](https://github.com/JetBrains/kotlin) 是上述组件的运行依赖。Copyright JetBrains s.r.o. and Kotlin Programming Language contributors.
