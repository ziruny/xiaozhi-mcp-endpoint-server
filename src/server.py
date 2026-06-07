"""
MCP Endpoint Server
主服务器文件
"""

import sys
import json
import signal
import uvicorn
from urllib.parse import quote
from .utils.config import config
from .utils.logger import get_logger
from .utils.aes_utils import decrypt, encrypt
from .utils.jsonrpc import (
    JSONRPCProtocol,
)
from src.utils.util import get_local_ip
from .utils import __version__
from contextlib import asynccontextmanager
from fastapi.responses import RedirectResponse
from fastapi.middleware.cors import CORSMiddleware
from .core.connection_manager import connection_manager
from .handlers.websocket_handler import websocket_handler
from .core.sse_bridge import sse_bridge_manager
from fastapi import FastAPI, WebSocket, WebSocketDisconnect

logger = get_logger()


async def validate_token_and_get_agent_id(websocket: WebSocket) -> str:
    """验证token并获取agentId"""
    token = websocket.query_params.get("token")
    if not token:
        logger.error("缺少token参数")
        await websocket.close(code=1008, reason="缺少token参数")
        return None

    data = decrypt(config.get("server", "key", ""), token)
    if not data:
        logger.error(f"token解密失败")
        await websocket.close(code=1008, reason="token解密失败")
        return None

    try:
        data = json.loads(data)
        agent_id = data.get("agentId")
        if not agent_id:
            logger.error("无对应agentId")
            await websocket.close(code=1008, reason="无对应agentId")
            return None
        return agent_id
    except json.JSONDecodeError:
        logger.error("token数据格式错误")
        await websocket.close(code=1008, reason="token数据格式错误")
        return None


@asynccontextmanager
async def lifespan(app: FastAPI):
    """应用生命周期管理"""
    logger.info("MCP Endpoint Server 正在启动...")
    local_ip = get_local_ip()
    port = config.getint("server", "port", 8004)
    key = config.get("server", "key", "")
    # 不在日志中暴露 key，只显示前8位
    masked_key = key[:8] + "****" if len(key) > 8 else "****"
    logger.info(f"智控台MCP参数配置: http://{local_ip}:{port}/mcp_endpoint/health?key={masked_key}")
    encrypted_token = encrypt(key, '{"agentId":"single_module"}')
    token = quote(encrypted_token)
    logger.info(f"单模块MCP接入点: ws://{local_ip}:{port}/mcp_endpoint/mcp/?token={token}")
    logger.info("请根据具体部署选择使用，请勿泄露给任何人")

    await sse_bridge_manager.start_all()

    yield

    await sse_bridge_manager.stop_all()
    logger.info("MCP Endpoint Server 已关闭")


app = FastAPI(
    title="MCP Endpoint Server",
    description="高效的WebSocket中转服务器",
    version=__version__,
    lifespan=lifespan,
)

if config.getboolean("security", "enable_cors", True):
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[config.get("security", "allowed_origins", "*")],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )


@app.get("/")
async def redirect_root():
    return RedirectResponse(url="/mcp_endpoint/")


@app.get("/mcp_endpoint/")
async def root():
    response = JSONRPCProtocol.create_success_response(
        result={
            "message": "MCP Endpoint Server",
            "version": __version__,
            "status": "running",
        }
    )
    return JSONRPCProtocol.to_dict(response)


@app.get("/mcp_endpoint/health")
async def health_check(key: str = None, agentid: str = None):
    """健康检查接口"""
    expected_key = config.get("server", "key", "")
    if not key or key != expected_key:
        response = JSONRPCProtocol.create_error_response(
            error_code=JSONRPCProtocol.AUTHENTICATION_ERROR,
            error_message="密钥验证失败",
            error_data={"details": "提供的密钥无效或缺失"},
        )
        return JSONRPCProtocol.to_dict(response)

    if agentid:
        response = JSONRPCProtocol.create_success_response(
            result=connection_manager.get_agent_tools_summary(agentid)
        )
        return JSONRPCProtocol.to_dict(response)

    response = JSONRPCProtocol.create_success_response(
        result={"status": "success", "message": "ok"}
    )
    return JSONRPCProtocol.to_dict(response)


@app.websocket("/mcp_endpoint/mcp/")
async def websocket_tool_endpoint(websocket: WebSocket):
    """MCP服务器端WebSocket端点"""
    await websocket.accept()
    agent_id = await validate_token_and_get_agent_id(websocket)
    if not agent_id:
        return
    mcp_connection_uuid = None
    try:
        mcp_connection_uuid = await connection_manager.register_mcp_server_connection(agent_id, websocket)
        logger.info(f"MCP服务器连接已建立: {agent_id} (UUID: {mcp_connection_uuid})")
        while True:
            try:
                message = await websocket.receive_text()
                await websocket_handler._handle_mcp_server_message(agent_id, mcp_connection_uuid, message)
            except WebSocketDisconnect:
                break
            except Exception as e:
                logger.error(f"处理MCP服务器消息时发生错误: {e}")
                break
    except Exception as e:
        logger.error(f"处理MCP服务器连接时发生错误: {e}")
    finally:
        if mcp_connection_uuid:
            await connection_manager.unregister_mcp_server_connection(agent_id, mcp_connection_uuid)
            logger.info(f"MCP服务器连接已关闭: {agent_id} (UUID: {mcp_connection_uuid})")


@app.websocket("/mcp_endpoint/call/")
async def websocket_robot_endpoint(websocket: WebSocket):
    """小智端WebSocket端点"""
    await websocket.accept()
    agent_id = await validate_token_and_get_agent_id(websocket)
    if not agent_id:
        return
    try:
        connection_uuid = await connection_manager.register_robot_connection(agent_id, websocket)
        logger.info(f"小智端连接已建立: {agent_id} (UUID: {connection_uuid})")
        while True:
            try:
                message = await websocket.receive_text()
                await websocket_handler._handle_robot_message(agent_id, message, connection_uuid)
            except WebSocketDisconnect:
                break
            except Exception as e:
                logger.error(f"处理小智端消息时发生错误: {e}")
                break
    except Exception as e:
        logger.error(f"处理小智端连接时发生错误: {e}")
    finally:
        await connection_manager.unregister_robot_connection(connection_uuid)
        logger.info(f"小智端连接已关闭: {agent_id} (UUID: {connection_uuid})")


def signal_handler(signum, frame):
    logger.info(f"收到信号 {signum}，正在关闭服务器...")
    sys.exit(0)


def main():
    """主函数"""
    from .utils.logger import logger_manager
    logger_manager.setup_uvicorn_logging()
    signal.signal(signal.SIGINT, signal_handler)
    signal.signal(signal.SIGTERM, signal_handler)
    host = config.get("server", "host", "127.0.0.1")
    port = config.getint("server", "port", 8004)
    debug = config.getboolean("server", "debug", False)
    logger.info(f"启动MCP Endpoint Server: {host}:{port}")
    uvicorn.run(
        "src.server:app",
        host=host,
        port=port,
        reload=debug,
        log_level=config.get("server", "log_level", "INFO").lower(),
        access_log=False,
        log_config=None,
        use_colors=True,
    )


if __name__ == "__main__":
    main()
