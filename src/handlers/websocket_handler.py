"""
WebSocket处理器
处理工具端和小智端的WebSocket连接
"""

import json
from ..core.connection_manager import connection_manager
from ..utils.logger import get_logger
from ..utils.jsonrpc import (
    create_tool_not_connected_error,
    create_forward_failed_error,
    JSONRPCProtocol,
)

logger = get_logger()


class WebSocketHandler:
    """WebSocket处理器"""

    def __init__(self):
        pass

    async def _handle_mcp_server_message(self, agent_id: str, mcp_connection_uuid: str, message: str):
        """处理MCP服务器消息"""
        try:
            logger.debug(f"收到MCP服务器消息: {agent_id} (UUID: {mcp_connection_uuid}) - {message}")
            try:
                message_data = json.loads(message)
                logger.debug(f"---------MCP服务器消息---------: {message_data}")
                if self._is_tools_list_response(message_data):
                    logger.debug(f"收到工具列表响应: {agent_id} (UUID: {mcp_connection_uuid})")
                    self._handle_tools_list_response(agent_id, mcp_connection_uuid, message_data)
                if self._is_initialize_response(message_data):
                    logger.debug(f"收到初始化响应: {agent_id} (UUID: {mcp_connection_uuid})")
                    self._handle_initialize_response(agent_id, mcp_connection_uuid, message_data)
                transformed_id = message_data.get("id")
                if transformed_id and transformed_id in connection_manager.pending_responses:
                    pending = connection_manager.add_server_response(transformed_id, mcp_connection_uuid, message_data)
                    if pending:
                        aggregated_response = connection_manager.aggregate_responses(pending)
                        logger.debug(f"---------聚合响应---------: {aggregated_response}")
                        connection_uuid, restored_message = (
                            connection_manager.restore_jsonrpc_message(aggregated_response)
                        )
                        if connection_uuid:
                            success = await connection_manager.forward_to_robot_by_uuid(
                                connection_uuid, restored_message
                            )
                            if not success:
                                logger.error(f"转发消息给特定小智端连接失败: {connection_uuid}")
                        else:
                            logger.error(f"没有特定目标，无法转发消息")
                        connection_manager.remove_pending_response(transformed_id)
            except json.JSONDecodeError:
                logger.error(f"由于消息不是JSON格式，已忽略: {message}")
        except json.JSONDecodeError:
            logger.error(f"MCP服务器消息格式错误: {message}")
        except Exception as e:
            logger.error(f"处理MCP服务器消息时发生错误: {e}")

    def _is_tools_list_response(self, message_data: dict) -> bool:
        return (
            message_data.get("jsonrpc") == "2.0"
            and "result" in message_data
            and isinstance(message_data.get("result"), dict)
            and "tools" in message_data.get("result", {})
        )

    def _is_initialize_response(self, message_data: dict) -> bool:
        return (
            message_data.get("jsonrpc") == "2.0"
            and "result" in message_data
            and isinstance(message_data.get("result"), dict)
            and "protocolVersion" in message_data.get("result", {})
        )

    def _handle_tools_list_response(self, agent_id: str, mcp_connection_uuid: str, message_data: dict):
        try:
            result = message_data.get("result", {})
            tools = result.get("tools", [])
            connection_manager.update_tool_list(agent_id, mcp_connection_uuid, tools)
        except Exception as e:
            logger.error(f"处理工具列表响应时发生错误: {e}")

    def _handle_initialize_response(self, agent_id: str, mcp_connection_uuid: str, message_data: dict):
        try:
            result = message_data.get("result", {})
            connection_manager.update_server_info(agent_id, mcp_connection_uuid, result)
        except Exception as e:
            logger.error(f"处理初始化响应时发生错误: {e}")

    async def _handle_robot_message(
        self, agent_id: str, message: str, connection_uuid: str
    ):
        """处理小智端消息"""
        try:
            logger.debug(
                f"收到小智端消息: {agent_id} (UUID: {connection_uuid}) - {message}"
            )
            request_id = None
            message_data = None
            transformed_message_data = None
            try:
                message_data = json.loads(message)
                request_id = message_data.get("id")
                if self._is_tool_call_request(message_data):
                    logger.info(f"收到工具调用请求: {agent_id} (UUID: {connection_uuid})")
                    await self._handle_tool_call_request(message_data, agent_id, connection_uuid, request_id)
                    return
                transformed_message_data = connection_manager.transform_jsonrpc_message(
                    message_data, connection_uuid
                )
                logger.debug(
                    f"转换后的消息ID: {message_data.get('id')} -> {transformed_message_data.get('id')}"
                )
            except json.JSONDecodeError:
                logger.warning(f"小智端消息不是有效的JSON格式: {message}")

            if not connection_manager.get_agent_mcp_connections(agent_id):
                logger.warning(f"智能体没有连接的MCP服务器: {agent_id}")
                error_message = create_tool_not_connected_error(request_id, agent_id)
                await connection_manager.forward_to_robot_by_uuid(
                    connection_uuid, error_message
                )
                return

            mcp_connections = connection_manager.get_agent_mcp_connections(agent_id)

            # 分离真实连接和虚拟连接
            real_connections = []
            virtual_connections = []
            for mcp_uuid in mcp_connections:
                conn = connection_manager.mcp_server_connections.get(agent_id, {}).get(mcp_uuid)
                if conn and getattr(conn, "is_virtual", False):
                    virtual_connections.append(mcp_uuid)
                elif connection_manager.is_mcp_server_connected(agent_id, mcp_uuid):
                    real_connections.append(mcp_uuid)

            # 对虚拟连接：直接构造响应（不需要转发）
            if virtual_connections and not real_connections:
                method = message_data.get("method") if message_data else None
                if method == "tools/list":
                    all_tools = connection_manager.get_all_tools(agent_id)
                    response = {
                        "jsonrpc": "2.0",
                        "id": request_id,
                        "result": {"tools": all_tools}
                    }
                    await connection_manager.forward_to_robot_by_uuid(connection_uuid, response)
                    logger.debug(f"虚拟连接返回工具列表: {len(all_tools)} 个工具")
                elif method == "initialize":
                    response = {
                        "jsonrpc": "2.0",
                        "id": request_id,
                        "result": {
                            "protocolVersion": "2024-11-05",
                            "capabilities": {"tools": {}},
                            "serverInfo": {"name": "mcp-endpoint-server", "version": "0.0.7"}
                        }
                    }
                    await connection_manager.forward_to_robot_by_uuid(connection_uuid, response)
                    logger.debug("虚拟连接返回 initialize 响应")
                elif method == "notifications/initialized":
                    logger.debug("虚拟连接忽略 notifications/initialized")
                elif method == "ping":
                    response = {"jsonrpc": "2.0", "id": request_id, "result": {}}
                    await connection_manager.forward_to_robot_by_uuid(connection_uuid, response)
                else:
                    logger.warning(f"虚拟连接不支持的方法: {method}")
                return

            # 对真实连接：走原有转发逻辑
            if not real_connections:
                logger.error(f"没有可用的MCP服务器: {agent_id}")
                error_message = create_forward_failed_error(request_id, agent_id)
                await connection_manager.forward_to_robot_by_uuid(
                    connection_uuid, error_message
                )
                return

            transformed_message = json.dumps(
                transformed_message_data, ensure_ascii=False
            )

            transformed_request_id = transformed_message_data.get("id")
            if transformed_request_id:
                connection_manager.register_pending_response(
                    transformed_request_id, request_id, connection_uuid, real_connections
                )

            success_count = 0
            for mcp_connection_uuid in real_connections:
                logger.debug(f"转发消息给MCP服务器: {agent_id} (UUID: {mcp_connection_uuid})")
                success = await connection_manager.forward_to_mcp_server(
                    agent_id, mcp_connection_uuid, transformed_message
                )
                if success:
                    success_count += 1

            if success_count == 0:
                logger.error(f"转发消息给所有MCP服务器失败: {agent_id}")
                error_message = create_forward_failed_error(request_id, agent_id)
                await connection_manager.forward_to_robot_by_uuid(
                    connection_uuid, error_message
                )
                if transformed_request_id:
                    connection_manager.remove_pending_response(transformed_request_id)

        except json.JSONDecodeError:
            logger.error(f"小智端消息格式错误: {message}")
        except Exception as e:
            logger.error(f"处理小智端消息时发生错误: {e}")

    def _is_tools_list_request(self, message_data: dict) -> bool:
        return (
            message_data.get("jsonrpc") == "2.0"
            and message_data.get("method") == "tools/list"
        )

    def _is_tool_call_request(self, message_data: dict) -> bool:
        return (
            message_data.get("jsonrpc") == "2.0"
            and message_data.get("method") == "tools/call"
        )

    async def _handle_tool_call_request(self, message_data: dict, agent_id: str, connection_uuid: str, request_id):
        """处理工具调用请求（支持虚拟连接）"""
        try:
            params = message_data.get("params", {})
            tool_name = params.get("name")
            if not tool_name:
                error_response = JSONRPCProtocol.create_error_response(
                    error_code=JSONRPCProtocol.INVALID_PARAMS,
                    error_message="缺少工具名称",
                    request_id=request_id
                )
                await connection_manager.forward_to_robot_by_uuid(
                    connection_uuid, JSONRPCProtocol.to_dict(error_response)
                )
                return

            mcp_connection_uuid = connection_manager.find_tool_connection(agent_id, tool_name)
            if not mcp_connection_uuid:
                error_response = JSONRPCProtocol.create_error_response(
                    error_code=JSONRPCProtocol.METHOD_NOT_FOUND,
                    error_message=f"工具 '{tool_name}' 不存在",
                    request_id=request_id
                )
                await connection_manager.forward_to_robot_by_uuid(
                    connection_uuid, JSONRPCProtocol.to_dict(error_response)
                )
                return

            # 检查是否为虚拟连接（SSE 桥接）
            mcp_conn = connection_manager.mcp_server_connections.get(agent_id, {}).get(mcp_connection_uuid)
            if mcp_conn and getattr(mcp_conn, "is_virtual", False):
                from ..core.sse_bridge import sse_bridge_manager
                bridge = sse_bridge_manager.get_bridge_for_connection(mcp_connection_uuid)
                if bridge:
                    try:
                        arguments = params.get("arguments", {})
                        result = await bridge.call_tool(tool_name, arguments)
                        response = JSONRPCProtocol.create_success_response(
                            result=result, request_id=request_id
                        )
                        await connection_manager.forward_to_robot_by_uuid(
                            connection_uuid, JSONRPCProtocol.to_dict(response)
                        )
                        logger.info(f"SSE 桥接工具调用成功: {tool_name}")
                    except Exception as e:
                        error_response = JSONRPCProtocol.create_error_response(
                            error_code=JSONRPCProtocol.INTERNAL_ERROR,
                            error_message=f"SSE 桥接工具调用失败: {str(e)}",
                            request_id=request_id
                        )
                        await connection_manager.forward_to_robot_by_uuid(
                            connection_uuid, JSONRPCProtocol.to_dict(error_response)
                        )
                else:
                    error_response = JSONRPCProtocol.create_error_response(
                        error_code=JSONRPCProtocol.TOOL_NOT_CONNECTED,
                        error_message="SSE 桥接器未找到",
                        request_id=request_id
                    )
                    await connection_manager.forward_to_robot_by_uuid(
                        connection_uuid, JSONRPCProtocol.to_dict(error_response)
                    )
                return

            # 真实 WebSocket 连接：走原有逻辑
            if not connection_manager.is_mcp_server_connected(agent_id, mcp_connection_uuid):
                error_response = JSONRPCProtocol.create_error_response(
                    error_code=JSONRPCProtocol.TOOL_NOT_CONNECTED,
                    error_message="工具对应的MCP连接未连接",
                    request_id=request_id
                )
                await connection_manager.forward_to_robot_by_uuid(
                    connection_uuid, JSONRPCProtocol.to_dict(error_response)
                )
                return

            transformed_message_data = connection_manager.transform_jsonrpc_message(
                message_data, connection_uuid
            )
            transformed_message = json.dumps(
                transformed_message_data, ensure_ascii=False
            )
            transformed_request_id = transformed_message_data.get("id")
            if transformed_request_id:
                connection_manager.register_pending_response(
                    transformed_request_id, request_id, connection_uuid, [mcp_connection_uuid]
                )
            success = await connection_manager.forward_to_mcp_server(
                agent_id, mcp_connection_uuid, transformed_message
            )
            if not success:
                error_response = JSONRPCProtocol.create_error_response(
                    error_code=JSONRPCProtocol.FORWARD_FAILED,
                    error_message="转发工具调用请求失败",
                    request_id=request_id
                )
                await connection_manager.forward_to_robot_by_uuid(
                    connection_uuid, JSONRPCProtocol.to_dict(error_response)
                )
                if transformed_request_id:
                    connection_manager.remove_pending_response(transformed_request_id)
            logger.info(f"已转发工具调用请求: {tool_name} -> {agent_id} (UUID: {mcp_connection_uuid})")
        except Exception as e:
            logger.error(f"处理工具调用请求时发生错误: {e}")
            error_response = JSONRPCProtocol.create_error_response(
                error_code=JSONRPCProtocol.INTERNAL_ERROR,
                error_message="处理工具调用请求时发生错误",
                request_id=request_id
            )
            await connection_manager.forward_to_robot_by_uuid(
                connection_uuid, JSONRPCProtocol.to_dict(error_response)
            )


websocket_handler = WebSocketHandler()
