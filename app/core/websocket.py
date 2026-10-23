"""
WebSocket Connection Manager для реал-тайм оповещений PORTUS.
Обеспечивает мгновенную передачу событий о новых анкетах и смене статусов без HTTP-полинга.
"""
import json
import logging
from typing import Any, List
from fastapi import WebSocket

logger = logging.getLogger("portus.websocket")

class ConnectionManager:
    def __init__(self):
        # Список активных сокетов
        self.active_connections: List[WebSocket] = []

    async def connect(self, websocket: WebSocket):
        await websocket.accept()
        self.active_connections.append(websocket)
        logger.info(f"🟢 [WS] Клиент подключился. Всего активных сокетов: {len(self.active_connections)}")

    def disconnect(self, websocket: WebSocket):
        if websocket in self.active_connections:
            self.active_connections.remove(websocket)
            logger.info(f"🔴 [WS] Клиент отключился. Всего активных сокетов: {len(self.active_connections)}")

    async def broadcast(self, message: dict[str, Any]):
        """
        Мгновенная рассылка события всем подключенным клиентам (HR-панель, личные кабинеты пользователей).
        """
        payload = json.dumps(message, ensure_ascii=False)
        disconnected = []
        for connection in list(self.active_connections):
            try:
                await connection.send_text(payload)
            except Exception as e:
                logger.warning(f"⚠️ [WS] Ошибка отправки клиенту: {e}")
                disconnected.append(connection)

        for conn in disconnected:
            self.disconnect(conn)

# Глобальный синглтон менеджера сокетов
ws_manager = ConnectionManager()
