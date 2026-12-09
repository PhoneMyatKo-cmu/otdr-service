import json
from typing import Any

import aiomqtt

from app.core.config import Settings

RESULT_TOPIC = "otdr/measurement_result"


class MqttResultPublisher:
    def __init__(self, settings: Settings) -> None:
        self._broker = settings.mqtt_broker
        self._port = settings.mqtt_port

    async def publish_result(
        self,
        measurement_id: str,
        result: dict[str, Any],
    ) -> None:
        payload = json.dumps(
            {
                "measurement_id": measurement_id,
                "status": "complete",
                "result": result,
            }
        )
        async with aiomqtt.Client(
            hostname=self._broker,
            port=self._port,
        ) as client:
            await client.publish(
                RESULT_TOPIC,
                payload,
                qos=0,
                retain=False,
            )
