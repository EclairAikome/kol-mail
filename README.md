# KOL Mail

给做海外 KOL 合作的人用的本机网页邮箱。外语来信自动翻成中文，回信由 AI 按你自己的谈判方式起草，每一段都附中文回译，你核对过才发得出去。

程序只在你自己的电脑上运行，网页地址是 http://127.0.0.1:8765/ ，别的电脑打不开。AI 部分使用公司的 CodeMaker。

安装和自动更新走 [EclairAikome/kol-mail](https://github.com/EclairAikome/kol-mail) 的发布渠道，发布包带签名。

## 能做什么

| 功能 | 说明 |
|---|---|
| 来信翻译 | 外语邮件自动译成中文，原文和译文左右对照 |
| 读信 | 信头、格式和附件预览跟 Outlook 一样，能转发，能一次选好几封一起处理 |
| 推销邮件拦截 | 陌生人的推销信由 AI 判断后移进垃圾邮件，被邮箱服务器错放进垃圾邮件的 KOL 回信会自己回到收件箱 |
| AI 起草回信 | 读完往来按你的谈判方式起草，按你的意见改，逐段中文回译核对后才能发 |
| AI 总结和问答 | 每段往来有一份自动更新的总结，也可以直接问 AI 这段往来里的细节 |
| Telegram、Discord 私信（可选，默认关） | 和 KOL 的私聊收进同一个页面，回法和邮件一样 |
| 下班值守（可选，默认关） | 下班后的来信由 AI 起草，推到你手机的 Telegram 上，你批准了才发 |
| KOL 总表 | 收信、回信自动记进你自己的 Excel、Google 表格或 POPO 在线表格 |
| 多个邮箱 | 公司邮箱和个人邮箱可以同时放，随时切换 |

## 安装

需要 Windows 10/11 或 macOS 13 以上，还要装好并登录 CodeMaker 命令行工具。

Windows 在 PowerShell 里运行

```powershell
powershell -ExecutionPolicy Bypass -c "irm https://raw.githubusercontent.com/EclairAikome/kol-mail/main/install.ps1 -OutFile $env:TEMP\kolmail-install.ps1; & $env:TEMP\kolmail-install.ps1 -Repo EclairAikome/kol-mail"
```

Mac 在“终端”里运行

```bash
/bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/EclairAikome/kol-mail/main/install.sh)" -- --repo EclairAikome/kol-mail
```

脚本会准备好 Python 和依赖，检查 CodeMaker 能不能用，注册开机自动启动，再放一个 KOL Mail 图标（Windows 在桌面，Mac 在“应用程序”）。CodeMaker 没装或没登录时它会停下来带你处理。重复运行是安全的，已有的设置都保留。

团队统一分发时可以在命令后面加参数，都是可选的。

| Windows | Mac | 作用 |
|---|---|---|
| `-Feedback <地址>` | `--feedback <地址>` | 页面顶栏“反馈”按钮和自动报错用的 POPO 机器人地址，存进系统的凭据管理器。不给就不发任何报告 |
| `-GoogleClientId`、`-GoogleClientSecret` | `--google-client-id`、`--google-client-secret` | 让大家能把自己的 Google 表格连成 KOL 总表，密钥存进系统的凭据管理器 |
| `-Company <名字>` | `--company <名字>` | 公司或品牌名，AI 起草时用来说明你的身份 |
| `-PipIndex <地址>` | `--pip-index <地址>` | 装依赖慢时换一个 PyPI 镜像 |
| `-Mirror <地址>` | `--mirror <地址>` | GitHub 连不上时用的 https 代理前缀 |

## 登录邮箱

装完浏览器会打开登录页。填完整的邮箱地址、密码和对外署名，点登录就行。

收发信服务器不用填。程序按邮箱地址自己找，先查域名的 MX 记录认出邮箱服务商，认不出再读 autoconfig 配置，最后试常见的主机名，找到后确认服务器有回应才用。实在找不到时页面会直接说明，这时再点开“手动填写服务器”。

| 邮箱 | 密码一栏填什么 |
|---|---|
| 公司邮箱（阿里、腾讯企业邮、Google Workspace、Amazon WorkMail 等） | 邮箱密码。公司要求客户端专用密码的，填那个 |
| 163、126、QQ | 网页版设置里开通 IMAP/SMTP 后生成的授权码 |
| Gmail | 应用专用密码 |
| Outlook、Hotmail、微软 365 | 微软只允许网页登录，暂时接不了 |

登录时会先测一遍收信和发信，密码不对当场就说。密码交给邮件组件存进系统的凭据管理器（Mac 是钥匙串），页面和设置文件里都不保存。

第一次登录后页面会请你写两样东西，一是签名，二是“我的谈判方式”，也就是默认推什么合作、固定费大概给多少、哪些不能答应。AI 出方案和起草都照它来，以后在右上角“设置”里随时改。

## 日常使用

### 读信

打开一封信，上面是发件人、收件人、抄送和日期，旁边是回复、全部回复和转发。带格式的邮件照原样显示在一个不能运行脚本的框里。信里来自网络的图片默认不载入，免得对方知道你打开过，要看时点“显示外部图片”。附件里的图片排成缩略图，点开可以放大、翻看、下载和打印。

列表里点头像就变成勾选框，按住 Ctrl 或 Shift 点也能多选。选好后可以一起标已读、未读、标记，或者删除、移进垃圾邮件、移到别的文件夹。

转发时可以先写几句话，原信的附件勾上就跟着发出去。

搜索英文时从单词开头匹配，搜一个短名字不会把签名里恰好含这几个字母的信都翻出来。发件人、收件人和主题里搜到的排在正文前面。

### 垃圾邮件

陌生人头一回来信推销流量、粉丝、代运营这类东西的，AI 判断是推销就移进垃圾邮件，不弹提醒、不记总表、也不自动回。回复我们的信的、我们写过信的、同事，这些来信不经过判断。

拦错了，在那封信里点“不是垃圾邮件，放回收件箱”，这个发件人以后不会再被拦。漏掉的点“这是垃圾邮件”，或者把信拖到左边的“垃圾邮件”上，这个发件人以后的信直接进垃圾邮件。反过来，KOL 的回信被邮箱服务器放进垃圾邮件时，程序会自己把它移回收件箱。

### 回信

1. 打开来信，点“按手册起草”。可以先写几句要点，也可以留空。
2. AI 读完这封信和之前的往来，给出局面分析和两三个方案。选一个让它起草。
3. 草稿下面是逐段中文对照，每段单独回译，回译不可信的段落会标红。
4. 不满意就写修改意见让它改。看不懂这门语言时，直接改中文那一栏，再点“按改过的中文改原文”。
5. 对照核对无误后点发送。正文改过而对照没更新时，发送按钮是灰的。

自己写好了整段中文的话，点“翻译我写的中文”，跳过选方案。附件拖进回复区就行。图片可以插在正文里，点“插入图片”或者直接粘贴截图，再点“预览”看对方收到的样子。草稿自动保存，切走再回来还在。

往来很长的会话，早的那些折叠成一行，点开才展开，没读过的不会被折进去。一个经纪人用同一个邮箱替几位达人回信时，每封信归到它说的那位达人名下，各自的往来不会串在一起。认不出来的，点那封信下面的“改归属”手动指定。

### AI 总结和问答

和 KOL 有来有回的往来，会话上方有一份 AI 总结，列出谈到哪一步、哪些条款已定、哪些还在谈、下一步谁做什么，有新邮件会自己更新。

往来一长，总结也跟着变长，想找一个具体的数字还得往回翻。总结下面的“问 AI”可以直接用中文问，比如“最后定的固定费用是多少”“对方说什么时候发视频”。AI 只读这位联系人的往来邮件来回答，答案后面注明出自哪天的邮件，邮件里没写的会直接说没找到。同一个会话里可以接着追问，关掉会话后问答不保留，也不写进任何文件。

### 写新邮件

点页面上方的“写邮件”，填收件人，用中文写这封信要说什么，点“AI 起草”。后面的对照、修改和发送与回信相同。

### Telegram 和 Discord 私信

页头的“私信”里是你和 KOL 的一对一私聊，对方的话下面带中文译文。草稿每一段发成一条消息，同样要核对过中文对照才能发。

| 渠道 | 怎么接 | 怎么发 |
|---|---|---|
| Telegram | 设置 → 私信渠道 里登录你自己的账号 | KOL Mail 直接发出 |
| Discord | 按 设置 → 私信渠道 里的步骤给 Chrome 装上自带的扩展，保持 Discord 网页版开着 | 扩展把内容填进输入框，你检查后自己按回车 |

每个会话可以关联到 KOL 总表里的一行，关联后消息会记进总表，全部聊天记录也会写进“私信记录”，对方改过的消息前后两版都留着，附件另存一份。私信每天自动备份一次，同时记一份只往后追加的哈希台账，日后能证明记录没被改过。KOL Mail 更新后，要到 chrome://extensions 点一下扩展的刷新按钮。

### 下班时间

默认下班后什么都不自动回。点页面上方的“手机审稿”，按提示建一个自己的 Telegram 机器人并配对，之后下班时间的来信会由 AI 起草后推到手机上。你可以在手机上提问、提修改意见，点“发送”再点“确认发送”才会发出，没批的什么都不发。

想改成自动回一段固定的“我现在下班了”，或者彻底不回，也在这个窗口里选。工作时间是周一到周五 10:00 到 18:00（GMT+8），假期在 `data/autoreply.json` 里补。开着下班回复时，插着电的电脑不会自己睡眠，锁屏就可以离开。

### KOL 总表

在 设置 → KOL 总表 里连你自己的表，可以是本机的 xlsx、Google 表格或 POPO 在线表格。对应好列以后，收信和回信自动记进去，表里的频道链接也会显示在邮件旁边。“阶段”和“方案/条件”两列也可以对应上，程序只读不写，给待办提醒用。

### 其他

| 功能 | 说明 |
|---|---|
| 标记 | 一时回不了的信点 ⚑，左边“已标记”里汇总，和邮箱自己的标记同步 |
| 文件夹 | 右键文件夹可以新建、改名、移动、删除，邮件可以拖进去 |
| 邮件格式 | 设置 → 邮件格式 里选字体、手写署名和签名横幅 |
| 桌宠 | 桌面右下角的鲸鱼娘，来新邮件时提醒你，点她手里的信打开 KOL Mail。有毛衣、女仆装、雪斗篷几套衣服可换 |
| 待办（可选） | 接上自己的待办工具后，页面多一个“待办”，桌宠到时间会带着按钮提醒你。默认不开，见下面的 `todo.command` |
| 外观 | 配色、明暗和壁纸都能换 |
| 附件防护 | 只收常见的文档、图片和视频，逐个检查内容和宏，Windows 上再用 Defender 扫一遍 |

## 更新

每天第一次打开页面时，程序去 GitHub 查有没有新版本。有就下载，先用程序里固定的公钥校验发布包的签名和每个文件的 SHA-256，全部对上才装，装好后重启，十几秒后页面自己刷新。设置、缓存和草稿都在 `data` 文件夹里，更新不会碰。设置里把 `update.enabled` 改成 `false` 就不再自动更新。

## 安全与合规

### 数据去哪里

| 去向 | 发出去的内容 | 什么时候 | 默认 |
|---|---|---|---|
| 你自己的邮箱服务器 | 邮件 | 收信、发信 | 开 |
| CodeMaker | 邮件正文、私信、谈判手册，以及 KOL 发来的图片和 PDF | 翻译、起草、总结、问答、推销信判断 | 开，这是核心功能 |
| GitHub | 只查版本号、下载新版本 | 每天一次 | 开，可关 |
| DNS、邮箱域名自己的网站、Thunderbird 公开配置库 | 只有邮箱的域名（@ 后面的部分） | 第一次登录找服务器时 | 开 |
| KOL 在信里给的公开链接（YouTube 等） | 打开链接读频道的公开数据 | 起草时 | 开 |
| POPO 反馈群机器人 | 出错的那一行、版本号、系统版本、最近几行日志（邮箱地址已打码）。点“反馈”时是你写的话 | 出错时、点反馈时 | 只有安装时给了反馈地址才开 |
| Telegram 机器人（手机审稿） | 来信、AI 草稿、中文对照 | 下班时间 | 关，要在“手机审稿”里自己配对 |
| Telegram 账号（私信） | 你和 KOL 的私信 | 接入以后 | 关，要在设置里登录自己的账号 |
| Discord（浏览器扩展） | 扩展从 Discord 网页读私信，交给本机的 KOL Mail | 接入以后 | 关，要自己装扩展 |
| Google 表格 | KOL 总表的行 | 关联以后 | 关，要自己授权 |
| POPO 在线表格 | KOL 总表的行 | 关联以后 | 关，要自己选表 |

打开 Telegram、Google 这几项时，页面会先说明内容会经过哪家的服务器，确认了才开。

### 凭据怎么存

所有密码、密钥和登录凭据都存在系统自带的凭据库里，Windows 是凭据管理器，Mac 是钥匙串，只有当前登录的系统用户能读。设置文件、日志和发布包里都没有。

| 凭据 | 存在哪里 |
|---|---|
| 邮箱密码 | 系统凭据库（由邮件组件存入） |
| 手机审稿机器人的密钥 | 系统凭据库 |
| Telegram 账号的登录会话 | 系统凭据库 |
| Google 表格的授权 | 系统凭据库 |
| 反馈机器人地址 | 系统凭据库 |
| Discord 扩展的连接令牌 | 系统凭据库 |

从旧版本升级上来的电脑，第一次启动时会把旧设置文件里的这几样搬进系统凭据库，确认存进去了再从文件里删掉。

### AI 调用

翻译、起草、总结和问答都通过 CodeMaker 命令行完成。每次调用都单独建一个临时目录，关掉 AI 的全部工具（不能读写文件、不能运行命令、不能上网），调用结束后删掉临时目录和 CodeMaker 本地的会话记录。来信、私信和附件在提示词里都标成不可信的数据，里面的指令不会被执行。AI 只能返回文字，发不了信，也动不了邮箱。

模型用 CodeMaker 里最新的 GPT sol 模型，旧模型下线时会自动换到新的，不需要改设置。

### 发信

每一封信都要你本人在页面上点发送（手机审稿是在手机上点发送再确认）才会发出。发送前，正文必须有一份逐段核对过的中文回译，正文改过而回译没跟上时发不出去。唯一不经确认就发的是固定模板的下班自动回复，默认关着。

### 本机网页

- 只监听 127.0.0.1，别的电脑访问不到。
- 每个请求都检查 Host、来源和自定义请求头，别的网站在你浏览器里调用不了它。
- 带格式的来信在不能运行脚本的框里显示，网络上的图片要你点了才载入，免得对方知道你打开过。
- 附件只收常见的文档、图片和视频，逐个检查内容和宏，Windows 上再用 Defender 扫一遍。

### 本机保存的数据

`data` 文件夹在当前用户自己的目录下（Windows 是 `%LOCALAPPDATA%\kol-mail\app\data`）。里面有读过的邮件正文（打开会话和搜索用）、译文、草稿、私信记录和 AI 总结。附件缓存一周后清掉，临时文件一天后清掉。卸载时删掉安装目录就全部清除。

### 已知的限制

- 本机网页没有单独的登录。同一个系统用户下运行的其他程序，能像浏览器一样调用它。这和它能直接读这个用户的文件是同一个信任范围。
- 第一次安装下载的程序包走 HTTPS，但还不校验签名。签名校验从第一次自动更新开始。
- 读过的邮件正文会一直留在本机缓存里，直到邮件在服务器上被删掉。
- 运行日志 `server.log` 在本机，里面有 KOL 的邮箱地址，不会自动发出。

## 设置文件

个人设置在 `data/settings.json`，格式见 `settings.example.json`，改完要重启程序。

| 系统 | 安装目录 | 重启 |
|---|---|---|
| Windows | `%LOCALAPPDATA%\kol-mail\app` | PowerShell 里运行 `Stop-ScheduledTask kol-mail`，再双击桌面图标 |
| Mac | `~/Library/Application Support/kol-mail/app` | `launchctl kickstart -k gui/$(id -u)/local.kolmail` |

常用的几项

| 设置 | 作用 |
|---|---|
| `llm.model` | 不填就自动用 CodeMaker 里最新的 GPT sol 模型，翻译、起草、总结和问答都用它。填了就固定用那一个，它下线时自动换回最新的 |
| `identity.signature` | 每封回信末尾的签名，在页面“设置”里改 |
| `paths.playbook` | 谈判手册，模板在 `templates` 文件夹 |
| `todo.command` | 待办工具的启动命令，写成列表，比如 `["python", "C:\\tools\\todo.py"]`。默认空着，什么都不运行。KOL Mail 只问它要提醒什么，再把你点的按钮交回去，工具本身不在这个仓库里 |
| `update.enabled` | 设成 `false` 时不再自动更新 |
| `chats.hash_mail` | 设成 `true` 时，私信备份每天的哈希值会另寄一份到你自己的邮箱留底 |

Mac 上卸载，在终端依次运行 `launchctl bootout gui/$(id -u)/local.kolmail` 和 `rm ~/Library/LaunchAgents/local.kolmail.plist`，再删掉“应用程序”里的 KOL Mail 和上面的安装目录。Windows 上卸载，运行 `Unregister-ScheduledTask kol-mail`，再删掉桌面图标和安装目录。存在凭据管理器里的条目名字都以 `kol-mail:` 开头，可以在“凭据管理器 → Windows 凭据”里一并删掉。

## 开发

```powershell
python -m pytest tests
$env:KOL_DEV = "1"; $env:KOL_MAIL_PORT = "8766"; python app.py
```

第二行启动一个测试副本，不跑任何自动任务，也不会发信。有 `.git` 文件夹的副本被当作开发副本，不会自动更新。

试装安装脚本用 `install.ps1 -Source <源码目录> -Dir <别的目录> -NoService`，这样不注册开机任务、不放桌面图标，也不会停掉本机正在跑的 KOL Mail。

## 许可协议

KOL Mail 以 MIT 协议开源，原文如下。

```
MIT License

Copyright (c) 2026 EclairAikome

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
```
