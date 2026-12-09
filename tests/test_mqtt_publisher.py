import json

import pytest

from app.core.config import Settings
from app.external import mqtt_publisher
from app.external.mqtt_publisher import MqttResultPublisher, RESULT_TOPIC


@pytest.mark.asyncio
async def test_publish_result_sends_cidm_json_with_qos_zero_and_no_retain(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: dict[str, object] = {}

    class FakeClient:
        async def __aenter__(self) -> "FakeClient":
            return self

        async def __aexit__(self, *_: object) -> None:
            pass

        async def publish(
            self,
            topic: str,
            payload: str,
            *,
            qos: int,
            retain: bool,
        ) -> None:
            captured.update(
                topic=topic,
                payload=payload,
                qos=qos,
                retain=retain,
            )

    def fake_client(*, hostname: str, port: int) -> FakeClient:
        captured["hostname"] = hostname
        captured["port"] = port
        return FakeClient()

    monkeypatch.setattr(mqtt_publisher.aiomqtt, "Client", fake_client)
    publisher = MqttResultPublisher(
        Settings(_env_file=None, mqtt_broker="192.168.1.20", mqtt_port=1884)
    )
    cidm = {"id": "result-1", "events": [{"position": 3.2}]}

    await publisher.publish_result("measurement-1", cidm)

    assert captured["hostname"] == "192.168.1.20"
    assert captured["port"] == 1884
    assert captured["topic"] == RESULT_TOPIC == "otdr/measurement_result"
    assert json.loads(str(captured["payload"])) == {
        "measurement_id": "measurement-1",
        "status": "complete",
        "result": cidm,
    }
    assert captured["qos"] == 0
    assert captured["retain"] is False
