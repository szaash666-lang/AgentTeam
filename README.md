# AgentTeam

[![CI](https://github.com/szaash666-lang/AgentTeam/actions/workflows/ci.yml/badge.svg)](https://github.com/szaash666-lang/AgentTeam/actions/workflows/ci.yml)

多智能体协作的数字员工工作台：一个自然语言输入框，主管拆解目标、派单、调用工具、审阅并汇报。

跑在自己的 Windows 电脑上，浏览器打开即用；核心编排、技能、连接器、工作流都在这一个仓库里。

> 源码公开，但**禁止商用、禁止参赛**。完整条款见 [LICENSE](整合/LICENSE)。

## 能做什么

- **主对话**：说目标，主管拆成可验收的阶段，按岗位派给数字员工，汇总已审结果。
- **工作流**：把一次真实派单沉淀成模板，可改名、填企业信息与口径、选默认技能、限制工具权限；重跑时重新派单、重新审阅。
- **群聊协作**：群内用「聊天 / 分工 / 结果」安排员工、先后顺序与人工确认，保存分工与交付记录，可展开连线画布。
- **数字员工**：内置员工身份库与岗位模板，按技能、工具权限和模型配置区分。
- **技能与插件**：`技能/` 下 25 个本地技能（Git 仓库助手、周报、表格核对、电脑体检、知乎等），支持 MCP 工具接入与热重载。
- **连接器**：GitHub / GitLab / Gitee、QQ 邮箱、MCP 分别接入；连接配置与「已验证」状态分开记录。
- **多平台发布**：通过 Postiz 把同一成片发到 YouTube、TikTok、Instagram 和 X，复用媒体上传，保留人工确认闸门。
- **桌面与办公**：截屏、键鼠、窗口操控，Excel / Word / PPT 读写，终端会话。
- **聊天室**：只做讨论，结论可带回主对话作为草稿，不自动发送，也不当执行授权。

当前版本 `0.7.3`。

## 仓库结构

| 路径 | 内容 |
|---|---|
| `整合/` | **当前主线**：可直接运行的应用源码与资源 |
| `整合/wda/` | 服务主体：适配器、主管与岗位、模式、工具、工作流、连接器、MCP、安全闸门 |
| `整合/ui/` | React + Vite 前端；`ui/dist` 是构建产物，默认首页直接指向它 |
| `整合/core/` | 可选 Go 加速器：CSV 汇总与大文件扫描，缺失时自动回落到 Python |
| `整合/技能/`、`整合/开放技能/` | 本地技能说明与脚本 |
| `整合/脚本/` | 自测与验收脚本：工作流、界面无头、性能、安全、连接器等 |
| `整合/部署/` | Linux 服务器部署样例：systemd、nginx、升级与备份 |
| `整合/文档/` | 架构、模型接入、MCP、插件、界面、性能与安全审查记录 |
| `整合/使用说明.md` | 面向使用者的完整手册（模式、邮箱、GitHub、微信、模型、安全边界） |
| `整合/变更记录.md` | 逐条变更历史 |
| `upstream/agent-team/` | Gitee `bro-bo/agent-team` `04fd012` 的只读快照，仅作对照，不参与运行 |
| `.github/workflows/ci.yml` | CI：Python 测试（Windows）+ 前端构建（Ubuntu） |

## 快速开始

环境：Windows 10/11，Python 3.10+。

```powershell
cd 整合
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
copy 配置\配置示例.yaml 配置\配置.yaml
.venv\Scripts\python 启动.py
```

也可以直接双击 `整合/装环境.py`：它会自动建 `.venv`、装依赖（优先国内镜像）并验证启动。

启动后打开 <http://127.0.0.1:8848>，或使用程序内嵌窗口版本。

### 配置模型

编辑 `整合/配置/配置.yaml`：

- `ai.provider`：供应商
- `ai.api_key`：你自己的模型 Key

也可以用环境变量 `AI_API_KEY`，此时配置里的 Key 显示为只读。仓库不含任何真实凭据。

内置供应商与模型清单：

```powershell
.venv\Scripts\python 启动.py --providers
```

## 常用命令

在 `整合/` 目录下执行：

| 命令 | 作用 |
|---|---|
| `python 启动.py` | 打开程序窗口 |
| `python 启动.py --server` | 只起服务，不开界面 |
| `python 启动.py --open` | 用默认浏览器打开 |
| `python 启动.py --check` | 启动前自检：依赖 / 配置 / 目录 / AI 连通性 |
| `python 启动.py --say "你好"` | 不开通道，离线跑一条消息看路由与回复 |
| `python 启动.py --demo` | 生成演示 Excel / PPT 并跑一次办公流程 |
| `python 启动.py --providers` | 查看内置供应商与模型清单 |

## 前端构建

```powershell
cd 整合/ui
npm ci
npm run build
```

构建产物写入 `ui/dist`，后端 `wda/webapp.py` 直接使用它。CI 同样会执行 `npm ci` + `npm run build`。

## Linux 服务器部署

`整合/部署/` 提供 Ubuntu 22.04 / 24.04 的部署样例：

- `deploy.sh`：安装依赖、创建服务账号、配置 systemd 与 Nginx，可申请 Let's Encrypt 证书
- `systemd/agentteam.service`：后台服务与安全沙箱
- `nginx/agentteam.conf`：HTTP / WebSocket 反向代理
- `scripts/backup.sh`、`scripts/upgrade.sh`：备份与升级
- `requirements-server.txt`：不含 Windows GUI 与微信 PC 依赖

详见 [整合/部署/README-部署.md](整合/部署/README-部署.md)。不要把 `8848` 直接暴露到公网。

## 测试与 CI

```powershell
cd 整合
.venv\Scripts\python -m pytest tests -q
```

仓库自带大量专项自测脚本（位于 `整合/脚本/`），例如：

```powershell
.venv\Scripts\python 脚本\工作流自测.py
.venv\Scripts\python 脚本\工作流接口自测.py --browser
.venv\Scripts\python 脚本\界面无头验收.py
```

`--browser` 需要本机 Edge 与 Playwright 运行库，会用真实浏览器连本机服务走完工作流创建、设置、重开与重跑；模型应答为固定测试数据。

CI 在 `main` 分支与 Pull Request 上运行：

1. **Python tests**（`windows-latest`）：安装依赖后执行 `pytest tests -q`
2. **UI build**（`ubuntu-latest`）：`npm ci` + `npm run build`

## 安全边界

- 默认只监听 `127.0.0.1:8848`，并校验 `Host`，防止 DNS rebinding
- 对跨站请求做 CSRF 防护，WebSocket 同样校验来源
- 技能与工具的执行受权限闸门约束；危险操作保留人工确认
- 运行数据、真实配置、备份与本机环境均不纳入版本库

## 文档

- [使用说明](整合/使用说明.md)：模式、邮箱、代码托管、微信、模型、安全边界
- [变更记录](整合/变更记录.md)
- [群聊工作流工作台](整合/文档/群聊工作流工作台.md)
- [多平台视频发布（Postiz）](整合/文档/24-多平台视频发布-Postiz.md)
- [七人出海协作与客户端引导](整合/文档/25-七人出海协作与客户端引导.md)
- [接入知乎 CLI](整合/文档/接入知乎CLI.md)
- [企业后端](整合/文档/企业后端.md)
- [内核升级记录](整合/文档/内核升级-20261204.md)

## 许可

源码公开**不是**开源许可，也不接受把这些代码用进商业项目或拿去比赛。详见 [LICENSE](整合/LICENSE)：

- **允许**：读代码、克隆、在自己设备上运行，用于个人学习、研究、教学和非商业评估；可自用修改
- **禁止**：任何商业用途（含公司内部生产、对外服务、收费产品、投标演示）；任何竞赛与评比（学科竞赛、命题赛、黑客松、作品征集、评奖申报、课程评比）；再分发修改版；去除署名
- 商用或其他用途需事先取得书面授权

## 说明

运行需要自己的模型 API Key。仓库不含任何真实凭据、聊天数据或本机配置。
