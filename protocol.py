"""LDCP/1.0 message encoding, decoding, framing, and validation.

The protocol uses UTF-8 messages in this form:

    TYPE|{"field":"value"}\n
UDP discovery datagrams omit the final newline. TCP messages always include it.
"""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass
from enum import Enum, IntEnum
from typing import Any, BinaryIO, Mapping

PROTOCOL_VERSION = "LDCP/1.0"
DISCOVERY_PORT = 37020
MAX_WIRE_BYTES = 4096
MAX_TEXT_LENGTH = 2048
MAX_NICKNAME_LENGTH = 32
MAX_REASON_LENGTH = 128
TCP_TIMEOUT_SECONDS = 60.0


class MessageType(str, Enum):
    DISCOVER = "DISCOVER"
    HANDSHAKE = "HANDSHAKE"
    HANDSHAKE_RESPONSE = "HANDSHAKE_RESPONSE"
    TEXT = "TEXT"
    TEXT_RESPONSE = "TEXT_RESPONSE"
    CLOSE = "CLOSE"
    CLOSE_RESPONSE = "CLOSE_RESPONSE"
    ERROR = "ERROR"


class ErrorCode(IntEnum):
    OK = 200
    MALFORMED_MESSAGE = 400
    INVALID_UUID = 401
    NICKNAME_MISMATCH = 403
    REQUEST_EXPIRED = 408
    INVALID_STATE = 409
    MESSAGE_TOO_LARGE = 413
    INVALID_FIELD = 422
    INTERNAL_ERROR = 500
    UNSUPPORTED_VERSION = 505


@dataclass(frozen=True)
class ProtocolMessage:
    message_type: MessageType
    payload: dict[str, Any]


class ProtocolError(Exception):
    """A protocol-level error with a numeric response code."""

    def __init__(self, code: int | ErrorCode, message: str) -> None:
        super().__init__(message)
        self.code = int(code)
        self.message = message


class ConnectionClosed(Exception):
    """Raised when the remote peer closes the TCP connection."""


def _require_object(payload: Any) -> dict[str, Any]:
    if not isinstance(payload, dict):
        raise ProtocolError(ErrorCode.MALFORMED_MESSAGE, "JSON payload must be an object")
    return payload


def _require_fields(payload: Mapping[str, Any], names: tuple[str, ...]) -> None:
    missing = [name for name in names if name not in payload]
    if missing:
        raise ProtocolError(
            ErrorCode.INVALID_FIELD,
            f"Missing required field(s): {', '.join(missing)}",
        )


def _require_string(
    payload: Mapping[str, Any],
    name: str,
    *,
    minimum: int = 1,
    maximum: int | None = None,
) -> str:
    value = payload.get(name)
    if not isinstance(value, str):
        raise ProtocolError(ErrorCode.INVALID_FIELD, f"Field '{name}' must be a string")
    if len(value) < minimum:
        raise ProtocolError(ErrorCode.INVALID_FIELD, f"Field '{name}' is too short")
    if maximum is not None and len(value) > maximum:
        raise ProtocolError(ErrorCode.INVALID_FIELD, f"Field '{name}' is too long")
    return value


def _require_integer(
    payload: Mapping[str, Any],
    name: str,
    *,
    minimum: int | None = None,
    maximum: int | None = None,
) -> int:
    value = payload.get(name)
    if isinstance(value, bool) or not isinstance(value, int):
        raise ProtocolError(ErrorCode.INVALID_FIELD, f"Field '{name}' must be an integer")
    if minimum is not None and value < minimum:
        raise ProtocolError(ErrorCode.INVALID_FIELD, f"Field '{name}' is below the allowed minimum")
    if maximum is not None and value > maximum:
        raise ProtocolError(ErrorCode.INVALID_FIELD, f"Field '{name}' is above the allowed maximum")
    return value


def validate_nickname(nickname: str) -> str:
    if not isinstance(nickname, str):
        raise ProtocolError(ErrorCode.INVALID_FIELD, "Nickname must be a string")
    nickname = nickname.strip()
    if not nickname:
        raise ProtocolError(ErrorCode.INVALID_FIELD, "Nickname cannot be empty")
    if len(nickname) > MAX_NICKNAME_LENGTH:
        raise ProtocolError(
            ErrorCode.INVALID_FIELD,
            f"Nickname cannot exceed {MAX_NICKNAME_LENGTH} characters",
        )
    return nickname


def validate_uuid(value: str) -> str:
    if not isinstance(value, str):
        raise ProtocolError(ErrorCode.INVALID_FIELD, "UUID must be a string")
    try:
        parsed = uuid.UUID(value)
    except (ValueError, AttributeError) as exc:
        raise ProtocolError(ErrorCode.INVALID_FIELD, "Invalid UUID format") from exc
    return str(parsed)


def validate_message(message: ProtocolMessage) -> None:
    """Validate all required fields for a parsed or outgoing message."""

    payload = _require_object(message.payload)
    message_type = message.message_type

    if message_type is MessageType.DISCOVER:
        _require_fields(payload, ("version", "recipient", "request_id", "expires_at", "tcp_port"))
        version = _require_string(payload, "version")
        if version != PROTOCOL_VERSION:
            raise ProtocolError(ErrorCode.UNSUPPORTED_VERSION, "Unsupported protocol version")
        validate_nickname(_require_string(payload, "recipient", maximum=MAX_NICKNAME_LENGTH))
        validate_uuid(_require_string(payload, "request_id"))
        _require_integer(payload, "expires_at", minimum=1)
        _require_integer(payload, "tcp_port", minimum=1, maximum=65535)
        return

    if message_type is MessageType.HANDSHAKE:
        _require_fields(payload, ("version", "request_id", "nickname"))
        version = _require_string(payload, "version")
        if version != PROTOCOL_VERSION:
            raise ProtocolError(ErrorCode.UNSUPPORTED_VERSION, "Unsupported protocol version")
        validate_uuid(_require_string(payload, "request_id"))
        validate_nickname(_require_string(payload, "nickname", maximum=MAX_NICKNAME_LENGTH))
        return

    if message_type is MessageType.HANDSHAKE_RESPONSE:
        _require_fields(payload, ("status", "code", "message"))
        status = _require_string(payload, "status")
        if status not in {"ACCEPTED", "REJECTED"}:
            raise ProtocolError(ErrorCode.INVALID_FIELD, "Invalid handshake status")
        _require_integer(payload, "code", minimum=100, maximum=599)
        _require_string(payload, "message", maximum=256)
        return

    if message_type is MessageType.TEXT:
        _require_fields(payload, ("sequence", "body"))
        _require_integer(payload, "sequence", minimum=1)
        _require_string(payload, "body", minimum=1, maximum=MAX_TEXT_LENGTH)
        return

    if message_type is MessageType.TEXT_RESPONSE:
        _require_fields(payload, ("reply_to", "status"))
        _require_integer(payload, "reply_to", minimum=1)
        status = _require_string(payload, "status")
        if status != "RECEIVED":
            raise ProtocolError(ErrorCode.INVALID_FIELD, "Invalid text response status")
        return

    if message_type is MessageType.CLOSE:
        _require_fields(payload, ("reason",))
        _require_string(payload, "reason", maximum=MAX_REASON_LENGTH)
        return

    if message_type is MessageType.CLOSE_RESPONSE:
        _require_fields(payload, ("status",))
        status = _require_string(payload, "status")
        if status != "CLOSED":
            raise ProtocolError(ErrorCode.INVALID_FIELD, "Invalid close response status")
        return

    if message_type is MessageType.ERROR:
        _require_fields(payload, ("code", "message"))
        _require_integer(payload, "code", minimum=100, maximum=599)
        _require_string(payload, "message", maximum=256)
        return

    raise ProtocolError(ErrorCode.MALFORMED_MESSAGE, "Unknown message type")


def encode_message(
    message_type: MessageType | str,
    payload: Mapping[str, Any],
    *,
    add_newline: bool = True,
) -> bytes:
    """Encode and validate one protocol message."""

    try:
        parsed_type = MessageType(message_type)
    except ValueError as exc:
        raise ProtocolError(ErrorCode.MALFORMED_MESSAGE, "Unknown message type") from exc

    message = ProtocolMessage(parsed_type, dict(payload))
    validate_message(message)

    json_payload = json.dumps(
        message.payload,
        ensure_ascii=False,
        separators=(",", ":"),
        sort_keys=True,
    )
    wire = f"{parsed_type.value}|{json_payload}"
    if add_newline:
        wire += "\n"

    encoded = wire.encode("utf-8")
    if len(encoded) > MAX_WIRE_BYTES:
        raise ProtocolError(
            ErrorCode.MESSAGE_TOO_LARGE,
            f"Encoded message exceeds {MAX_WIRE_BYTES} bytes",
        )
    return encoded


def decode_message(data: bytes) -> ProtocolMessage:
    """Decode and validate a complete UDP datagram or TCP line."""

    if not isinstance(data, (bytes, bytearray)):
        raise ProtocolError(ErrorCode.MALFORMED_MESSAGE, "Message must be bytes")
    if not data:
        raise ProtocolError(ErrorCode.MALFORMED_MESSAGE, "Message is empty")
    if len(data) > MAX_WIRE_BYTES:
        raise ProtocolError(ErrorCode.MESSAGE_TOO_LARGE, "Message is too large")

    try:
        text = bytes(data).decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ProtocolError(ErrorCode.MALFORMED_MESSAGE, "Message is not valid UTF-8") from exc

    text = text.rstrip("\r\n")
    if "|" not in text:
        raise ProtocolError(ErrorCode.MALFORMED_MESSAGE, "Missing type separator")

    type_text, json_text = text.split("|", 1)
    try:
        message_type = MessageType(type_text)
    except ValueError as exc:
        raise ProtocolError(ErrorCode.MALFORMED_MESSAGE, f"Unknown message type: {type_text}") from exc

    try:
        payload = json.loads(json_text)
    except json.JSONDecodeError as exc:
        raise ProtocolError(ErrorCode.MALFORMED_MESSAGE, "Invalid JSON payload") from exc

    message = ProtocolMessage(message_type, _require_object(payload))
    validate_message(message)
    return message


def send_message(
    stream: BinaryIO,
    message_type: MessageType | str,
    payload: Mapping[str, Any],
) -> None:
    stream.write(encode_message(message_type, payload, add_newline=True))
    stream.flush()


def receive_message(stream: BinaryIO) -> ProtocolMessage:
    line = stream.readline(MAX_WIRE_BYTES + 1)
    if line == b"":
        raise ConnectionClosed("The remote peer closed the connection")
    if len(line) > MAX_WIRE_BYTES:
        raise ProtocolError(ErrorCode.MESSAGE_TOO_LARGE, "Incoming TCP message is too large")
    if not line.endswith(b"\n"):
        raise ProtocolError(ErrorCode.MALFORMED_MESSAGE, "TCP message is missing newline framing")
    return decode_message(line)


def send_error(stream: BinaryIO, code: int | ErrorCode, message: str) -> None:
    send_message(
        stream,
        MessageType.ERROR,
        {"code": int(code), "message": message[:256]},
    )
