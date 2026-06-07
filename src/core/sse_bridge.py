"""
SSE 桥接器
连接远程 MCP Server（SSE / Streamable HTTP），将其工具注册为虚拟 MCP Server 连接
"""

import json
import asyncio
import uuid
from typing import Dict, Any, List, Optional
from ..utils.logger import get_logger
from ..utils.config import config

logger = get_logger()


class VirtualMCPServerConnection:
    """虚拟 MCP 服务器连接（用于桥接）"""

    def __init__(self, agent_id: str, bridge_name: str):
        self.websocket = None
        self.agent_id = agent_id
        self.connection_uuid = str(uuid.uuid4())
        self.bridge_name = bridge_name
        self.tools: Dict[str, Any] = {}
        self.server_info: Dict[str, Any] = {}
        self.is_virtual = True


class SSEBridge:
    """MCP 桥接器：连接远程 MCP Server（支持 SSE 和 Streamable HTTP）"""

    def __init__(self, name: str, url: str, agent_id: str, transport: str = "auto"):
        self.name = name
        self.url = url
        self.agent_id = agent_id
        self.transport = transport
        self.session = None
        self._transport_cm = None
        self._session_cm = None
        self._running = False
        self._task = None
        self._virtual_conn = None

    async def start(self):
        self._running = True
        self._task = asyncio.create_task(self._run_loop())
        logger.info(f"MCP 桥接器 [{self.name}] 已启动，目标: {self.url[:60]}...")

    async def stop(self):
        self._running = False
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
        await self._cleanup()
        logger.info(f"MCP 桥接器 [{self.name}] 已停止")

    async def _cleanup(self):
        """清理连接资源"""
        try:
            if self._session_cm:
                await self._session_cm.__aexit__(None, None, None)
                self._session_cm = None
                self.session = None
        except Exception as e:
            logger.debug(f"桥接器 [{self.name}] 清理 session 出错: {e}")
        try:
            if self._transport_cm:
                await self._transport_cm.__aexit__(None, None, None)
                self._transport_cm = None
        except Exception as e:
            logger.debug(f"桥接器 [{self.name}] 清理 transport 出错: {e}")

        # 从 connection_manager 中移除虚拟连接
        if self._virtual_conn:
            try:
                from .connection_manager import connection_manager
                await connection_manager.unregister_mcp_server_connection(
                    self.agent_id, self._virtual_conn.connection_uuid
                )
            except Exception as e:
                logger.debug(f"桥接器 [{self.name}] 移除虚拟连接出错: {e}")

    async def _run_loop(self):
        """主循环：连接、注册、保持运行、自动重连"""
        while self._running:
            try:
                await self._connect_and_register()
                # 保持连接，定期检测是否存活
                while self._running:
                    await asyncio.sleep(10)
                    # 尝试列出工具来检测连接是否存活
                    try:
                        if self.session:
                            await self.session.list_tools()
                    except Exception as e:
                        logger.warning(f"桥接器 [{self.name}] 连接检测失败，准备重连: {e}")
                        break
            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.error(f"桥接器 [{self.name}] 运行出错: {e}")

            await self._cleanup()
            self._virtual_conn = None

            if self._running:
                logger.info(f"桥接器 [{self.name}] 5秒后重连...")
                await asyncio.sleep(5)

    async def _connect_and_register(self):
        """连接远程 MCP Server 并注册工具"""
        from mcp import ClientSession

        logger.info(f"桥接器 [{self.name}] 正在连接: {self.url[:60]}...")

        read_stream, write_stream = await self._create_transport()
        self._session_cm = ClientSession(read_stream, write_stream)
        self.session = await self._session_cm.__aenter__()
        await self.session.initialize()
        logger.info(f"桥接器 [{self.name}] 初始化成功")

        tools_result = await self.session.list_tools()
        tools_list = tools_result.tools

        tools_json = []
        for t in tools_list:
            tool_def = {"name": t.name, "description": t.description or ""}
            if t.inputSchema:
                tool_def["inputSchema"] = t.inputSchema
            tools_json.append(tool_def)

        server_info = {"name": f"bridge-{self.name}", "version": "1.0.0"}

        from .connection_manager import connection_manager

        self._virtual_conn = VirtualMCPServerConnection(self.agent_id, self.name)
        self._virtual_conn.tools = {t["name"]: t for t in tools_json}
        self._virtual_conn.server_info = server_info

        async with connection_manager._lock:
            if self.agent_id not in connection_manager.mcp_server_connections:
                connection_manager.mcp_server_connections[self.agent_id] = {}
            connection_manager.mcp_server_connections[self.agent_id][
                self._virtual_conn.connection_uuid
            ] = self._virtual_conn

        logger.info(
            f"桥接器 [{self.name}] 注册成功，"
            f"UUID: {self._virtual_conn.connection_uuid}，"
            f"工具数量: {len(tools_json)}"
        )
        # 工具列表用 debug 级别，避免刷屏
        for t in tools_json:
            logger.debug(f"  - {t['name']}: {t.get('description', '')[:50]}")

    async def _create_transport(self):
        """根据配置或自动检测选择传输方式"""
        if self.transport == "sse":
            return await self._create_sse_transport()
        elif self.transport == "streamable_http":
            return await self._create_streamable_http_transport()
        else:
            # 自动检测：先尝试 streamable HTTP，失败则尝试 SSE
            try:
                return await self._create_streamable_http_transport()
            except Exception as e:
                logger.info(f"桥接器 [{self.name}] streamable HTTP 失败({e})，尝试 SSE...")
                return await self._create_sse_transport()

    async def _create_sse_transport(self):
        from mcp.client.sse import sse_client
        self._transport_cm = sse_client(self.url)
        read_stream, write_stream = await self._transport_cm.__aenter__()
        return read_stream, write_stream

    async def _create_streamable_http_transport(self):
        from mcp.client.streamable_http import streamablehttp_client
        self._transport_cm = streamablehttp_client(self.url)
        read_stream, write_stream, _ = await self._transport_cm.__aenter__()
        return read_stream, write_stream

    async def call_tool(self, tool_name: str, arguments: Dict[str, Any]) -> Any:
        if not self.session:
            raise RuntimeError(f"桥接器 [{self.name}] 未连接")

        try:
            result = await self.session.call_tool(tool_name, arguments)
            content = []
            for item in result.content:
                # 支持多种内容类型
                if hasattr(item, "text"):
                    content.append({"type": "text", "text": item.text})
                elif hasattr(item, "data"):
                    # 图片/音频等二进制内容
                    content.append({
                        "type": getattr(item, "type", "text"),
                        "data": item.data,
                        "mimeType": getattr(item, "mimeType", "application/octet-stream"),
                    })
                else:
                    content.append({"type": "text", "text": str(item)})
            return {"content": content}
        except Exception as e:
            logger.error(f"桥接器 [{self.name}] 工具调用失败: {e}")
            raise


class SSEBridgeManager:
    """桥接器管理器"""

    def __init__(self):
        self.bridges: Dict[str, SSEBridge] = {}

    async def start_all(self):
        mcp_servers_section = {}
        try:
            if config.config.has_section("mcp_servers"):
                mcp_servers_section = dict(config.config.items("mcp_servers"))
        except Exception as e:
            logger.warning(f"读取 mcp_servers 配置失败: {e}")

        if not mcp_servers_section:
            logger.info("未配置远程 MCP Server (mcp_servers 段为空)")
            return

        default_agent_id = mcp_servers_section.get("agent_id", "single_module")

        for name, value in mcp_servers_section.items():
            if name == "agent_id":
                continue
            if not value or value.strip() == "" or value.strip().startswith("#"):
                continue

            value = value.strip()
            # 支持格式: name = url 或 name = transport|url
            if "|" in value:
                transport, url = value.split("|", 1)
                transport = transport.strip()
                url = url.strip()
            else:
                transport = "auto"
                url = value

            bridge = SSEBridge(
                name=name, url=url, agent_id=default_agent_id, transport=transport
            )
            self.bridges[name] = bridge
            await bridge.start()

        if self.bridges:
            logger.info(f"已启动 {len(self.bridges)} 个 MCP 桥接器")

    async def stop_all(self):
        for name, bridge in self.bridges.items():
            await bridge.stop()
        self.bridges.clear()
        logger.info("所有 MCP 桥接器已停止")

    def get_bridge_for_connection(self, connection_uuid: str) -> Optional[SSEBridge]:
        for bridge in self.bridges.values():
            if (bridge._virtual_conn and
                    bridge._virtual_conn.connection_uuid == connection_uuid):
                return bridge
        return None


sse_bridge_manager = SSEBridgeManager()
