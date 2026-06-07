# MCP Endpoint Server

基于 [xinnan-tech/mcp-endpoint-server](https://github.com/xinnan-tech/mcp-endpoint-server) 二次开发，新增远程 MCP Server 桥接功能。

一个高效的 xiaozhi MCP 接入点服务器，用于 [xiaozhi-server](https://github.com/xinnan-tech/xiaozhi-esp32-server) 自定义 MCP 服务注册，方便拓展小智设备工具调用。

## 相对于原版的改动

- 🌉 **远程 MCP 桥接**: 支持通过 SSE / Streamable HTTP 协议连接远程 MCP Server（如 Tushare），无需本地部署
- 🔧 **虚拟连接**: 桥接的远程 MCP Server 以虚拟连接形式注册，与 WebSocket 接入的 MCP Server 统一管理
- 🛡️ **安全优化**: 启动日志中 key 脱敏显示
- 📝 **日志优化**: 工具列表降为 DEBUG 级别，避免刷屏

## 功能特性

- 🚀 **高性能**: 基于 FastAPI 和 WebSocket 的异步架构，支持高并发
- 🔄 **消息转发**: 自动转发工具端和小智端之间的消息
- 🔒 **连接管理**: 智能管理 WebSocket 连接，支持连接清理
- 📊 **监控统计**: 提供连接统计和健康检查接口
- ⚙️ **配置灵活**: 支持配置文件管理，易于部署和维护
- 🛡️ **错误处理**: 完善的错误处理和日志记录
- 🌐 **多服务器支持**: 支持一个智能体连接多个 MCP 服务器，统一管理工具列表和调用
- 🎯 **智能路由**: 根据工具名称自动路由到正确的服务器
- 📋 **统一工具列表**: 小智端可以获取所有服务器的工具列表
- 🌉 **远程 MCP 桥接**: 支持 SSE / Streamable HTTP 协议，自动检测传输方式

## 架构设计

```
┌─────────────┐     WebSocket      ┌────────────────────┐     WebSocket      ┌─────────────┐
│  MCP Server │ ── /mcp_endpoint/ ──▶│  MCP Endpoint      │◀── /mcp_endpoint/ ──│  小智设备    │
│  (工具提供方) │     /mcp/           │  Server (本项目)    │     /call/          │  (机器人端)  │
└─────────────┘                     └────────────────────┘                     └─────────────┘
                                           │
                                    SSE / Streamable HTTP
                                           │
                                    ┌──────▼──────┐
                                    │ 远程 MCP    │
                                    │ Server      │
                                    │ (如Tushare) │
                                    └─────────────┘
```

## 快速开始

### Docker 部署（推荐）

```bash
# 克隆仓库
git clone https://github.com/ziruny/xiaozhi-mcp-endpoint-server.git
cd xiaozhi-mcp-endpoint-server

# 启动
docker-compose up -d

# 查看日志
docker logs -f mcp-endpoint-server
```

启动后日志会输出连接地址：

```
智控台MCP参数配置: http://192.168.x.x:8004/mcp_endpoint/health?key=xxxxxxxx
单模块MCP接入点: ws://192.168.x.x:8004/mcp_endpoint/mcp/?token=xxxxx
```

### 本地部署

```bash
conda create -n mcp-endpoint python=3.10 -y
conda activate mcp-endpoint
pip install -r requirements.txt
python main.py
```

## 配置说明

配置文件位于 `data/.mcp-endpoint-server.cfg`（首次运行自动生成）：

```ini
[server]
host = 0.0.0.0
port = 8004
key = 自动生成的32位密钥

[mcp_servers]
# 远程 MCP Server 配置
# 格式：名称 = 地址（自动检测传输协议）
# 或：名称 = 协议|地址（指定协议：sse / streamable_http）
tushare = https://api.tushare.pro/mcp/?token=你的token
agent_id = single_module
```

### 远程 MCP Server 配置

在 `[mcp_servers]` 段添加远程 MCP Server：

```ini
[mcp_servers]
# 智能体 ID（需与智控台中的一致）
agent_id = single_module

# 自动检测协议
tushare = https://api.tushare.pro/mcp/?token=你的token

# 指定 SSE 协议
my_sse_server = sse|https://example.com/mcp/

# 指定 Streamable HTTP 协议
my_http_server = streamable_http|https://example.com/mcp/
```

重启容器生效：

```bash
docker-compose down && docker-compose up -d
```

### 健康检查

```bash
# 检查服务状态
curl "http://localhost:8004/mcp_endpoint/health?key=你的key"

# 查看已注册工具
curl "http://localhost:8004/mcp_endpoint/health?key=你的key&agentid=single_module"
```

## 在智控台中使用

1. 登录智控台（默认 http://你的IP:8002）
2. 进入「参数管理」
3. 找到 MCP 接入点配置，填入：
   ```
   http://你的IP:8004/mcp_endpoint/health?key=你的key
   ```
4. 保存后，进入智能体的「功能管理」，开启 MCP 接入点
5. 接入点会自动显示已注册的工具列表

## 接入教程

- [MCP 接入点部署使用指南](https://github.com/xinnan-tech/xiaozhi-esp32-server/blob/main/docs/mcp-endpoint-integration.md)

## 致谢

- 原项目：[xinnan-tech/mcp-endpoint-server](https://github.com/xinnan-tech/mcp-endpoint-server)
- 小智语音助手：[xinnan-tech/xiaozhi-esp32-server](https://github.com/xinnan-tech/xiaozhi-esp32-server)

## 技术细节

详见 [README_dev.md](./README_dev.md)
