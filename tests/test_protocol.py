import io
import unittest
import uuid

from protocol import (
    MAX_TEXT_LENGTH,
    MessageType,
    ProtocolError,
    decode_message,
    encode_message,
    receive_message,
    send_message,
)


class ProtocolTests(unittest.TestCase):
    def test_discovery_round_trip(self) -> None:
        request_id = str(uuid.uuid4())
        encoded = encode_message(
            MessageType.DISCOVER,
            {
                "version": "LDCP/1.0",
                "recipient": "ნინი",
                "request_id": request_id,
                "expires_at": 1_800_000_000_000,
                "tcp_port": 50000,
            },
            add_newline=False,
        )
        decoded = decode_message(encoded)
        self.assertEqual(decoded.message_type, MessageType.DISCOVER)
        self.assertEqual(decoded.payload["recipient"], "ნინი")
        self.assertEqual(decoded.payload["request_id"], request_id)

    def test_tcp_send_and_receive(self) -> None:
        stream = io.BytesIO()
        send_message(stream, MessageType.TEXT, {"sequence": 1, "body": "Hello"})
        stream.seek(0)
        message = receive_message(stream)
        self.assertEqual(message.message_type, MessageType.TEXT)
        self.assertEqual(message.payload["body"], "Hello")

    def test_invalid_uuid_is_rejected(self) -> None:
        with self.assertRaises(ProtocolError):
            encode_message(
                MessageType.HANDSHAKE,
                {
                    "version": "LDCP/1.0",
                    "request_id": "not-a-uuid",
                    "nickname": "nini",
                },
            )

    def test_unknown_message_type_is_rejected(self) -> None:
        with self.assertRaises(ProtocolError):
            decode_message(b"UNKNOWN|{}")

    def test_invalid_json_is_rejected(self) -> None:
        with self.assertRaises(ProtocolError):
            decode_message(b"TEXT|not-json")

    def test_empty_text_is_rejected(self) -> None:
        with self.assertRaises(ProtocolError):
            encode_message(MessageType.TEXT, {"sequence": 1, "body": ""})

    def test_overlong_text_is_rejected(self) -> None:
        with self.assertRaises(ProtocolError):
            encode_message(
                MessageType.TEXT,
                {"sequence": 1, "body": "x" * (MAX_TEXT_LENGTH + 1)},
            )

    def test_tcp_message_requires_newline(self) -> None:
        stream = io.BytesIO(b'TEXT|{"sequence":1,"body":"Hello"}')
        with self.assertRaises(ProtocolError):
            receive_message(stream)


if __name__ == "__main__":
    unittest.main()
