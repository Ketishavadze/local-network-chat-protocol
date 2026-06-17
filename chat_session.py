"""Shared stop-and-wait chat session logic for LDCP/1.0."""

from __future__ import annotations

from typing import BinaryIO, Literal

from protocol import (
    ConnectionClosed,
    ErrorCode,
    MAX_TEXT_LENGTH,
    MessageType,
    ProtocolError,
    receive_message,
    send_error,
    send_message,
)

ReceiveResult = Literal["text", "closed"]


class ChatSession:
    def __init__(self, stream: BinaryIO, peer_name: str) -> None:
        self.stream = stream
        self.peer_name = peer_name
        self.outgoing_sequence = 1
        self.expected_incoming_sequence = 1
        self.closed = False

    def send_text_and_wait_for_ack(self, body: str) -> None:
        body = body.strip()
        if not body:
            raise ProtocolError(ErrorCode.INVALID_FIELD, "Text message cannot be empty")
        if len(body) > MAX_TEXT_LENGTH:
            raise ProtocolError(
                ErrorCode.INVALID_FIELD,
                f"Text message cannot exceed {MAX_TEXT_LENGTH} characters",
            )

        sequence = self.outgoing_sequence
        send_message(
            self.stream,
            MessageType.TEXT,
            {"sequence": sequence, "body": body},
        )

        response = receive_message(self.stream)
        if response.message_type is MessageType.ERROR:
            raise ProtocolError(response.payload["code"], response.payload["message"])
        if response.message_type is MessageType.CLOSE:
            send_message(self.stream, MessageType.CLOSE_RESPONSE, {"status": "CLOSED"})
            self.closed = True
            raise ConnectionClosed(f"{self.peer_name} closed the connection")
        if response.message_type is not MessageType.TEXT_RESPONSE:
            send_error(
                self.stream,
                ErrorCode.INVALID_STATE,
                "Expected TEXT_RESPONSE after TEXT",
            )
            raise ProtocolError(ErrorCode.INVALID_STATE, "Expected TEXT_RESPONSE")
        if response.payload["reply_to"] != sequence:
            send_error(
                self.stream,
                ErrorCode.INVALID_STATE,
                "TEXT_RESPONSE refers to an unexpected sequence number",
            )
            raise ProtocolError(ErrorCode.INVALID_STATE, "Incorrect acknowledgement sequence")

        self.outgoing_sequence += 1

    def receive_text_and_acknowledge(self) -> ReceiveResult:
        message = receive_message(self.stream)

        if message.message_type is MessageType.CLOSE:
            send_message(self.stream, MessageType.CLOSE_RESPONSE, {"status": "CLOSED"})
            self.closed = True
            print(f"\n{self.peer_name} requested to close the connection.")
            return "closed"

        if message.message_type is MessageType.ERROR:
            raise ProtocolError(message.payload["code"], message.payload["message"])

        if message.message_type is not MessageType.TEXT:
            send_error(
                self.stream,
                ErrorCode.INVALID_STATE,
                "Expected TEXT or CLOSE in the current state",
            )
            raise ProtocolError(ErrorCode.INVALID_STATE, "Unexpected message type")

        sequence = message.payload["sequence"]
        if sequence != self.expected_incoming_sequence:
            send_error(
                self.stream,
                ErrorCode.INVALID_STATE,
                f"Expected sequence {self.expected_incoming_sequence}, received {sequence}",
            )
            raise ProtocolError(ErrorCode.INVALID_STATE, "Unexpected text sequence number")

        print(f"\n{self.peer_name}: {message.payload['body']}")
        send_message(
            self.stream,
            MessageType.TEXT_RESPONSE,
            {"reply_to": sequence, "status": "RECEIVED"},
        )
        self.expected_incoming_sequence += 1
        return "text"

    def request_close(self, reason: str = "USER_REQUEST") -> None:
        if self.closed:
            return

        send_message(self.stream, MessageType.CLOSE, {"reason": reason})
        response = receive_message(self.stream)
        if response.message_type is MessageType.CLOSE_RESPONSE:
            self.closed = True
            print("Connection closed cleanly.")
            return
        if response.message_type is MessageType.ERROR:
            raise ProtocolError(response.payload["code"], response.payload["message"])
        raise ProtocolError(ErrorCode.INVALID_STATE, "Expected CLOSE_RESPONSE")


def _prompt_message() -> str:
    try:
        return input("You (type /quit to close): ")
    except EOFError:
        return "/quit"


def run_initiator_chat(stream: BinaryIO, peer_name: str) -> None:
    """Initiator sends first, then both peers strictly alternate turns."""

    session = ChatSession(stream, peer_name)
    print("\nHandshake completed. You send the first message.")

    try:
        while not session.closed:
            body = _prompt_message()
            if body.strip().casefold() == "/quit":
                session.request_close()
                break
            try:
                session.send_text_and_wait_for_ack(body)
            except ProtocolError as exc:
                print(f"Cannot send message: [{exc.code}] {exc.message}")
                if exc.code in {ErrorCode.INVALID_FIELD, ErrorCode.MESSAGE_TOO_LARGE}:
                    continue
                raise

            if session.receive_text_and_acknowledge() == "closed":
                break
    except KeyboardInterrupt:
        print("\nInterrupted by user.")
        try:
            session.request_close("USER_INTERRUPT")
        except (ConnectionClosed, OSError, ProtocolError):
            pass


def run_recipient_chat(stream: BinaryIO, peer_name: str) -> None:
    """Recipient receives first, then both peers strictly alternate turns."""

    session = ChatSession(stream, peer_name)
    print("\nHandshake completed. Waiting for the Initiator's first message...")

    try:
        while not session.closed:
            if session.receive_text_and_acknowledge() == "closed":
                break

            while True:
                body = _prompt_message()
                if body.strip().casefold() == "/quit":
                    session.request_close()
                    return
                try:
                    session.send_text_and_wait_for_ack(body)
                    break
                except ProtocolError as exc:
                    print(f"Cannot send message: [{exc.code}] {exc.message}")
                    if exc.code in {ErrorCode.INVALID_FIELD, ErrorCode.MESSAGE_TOO_LARGE}:
                        continue
                    raise
    except KeyboardInterrupt:
        print("\nInterrupted by user.")
        try:
            session.request_close("USER_INTERRUPT")
        except (ConnectionClosed, OSError, ProtocolError):
            pass
