"""
Creates a TCP listener, broadcasts a UDP discovery request, validates the
Recipient's UUID handshake, and starts an alternating chat session.
"""

from __future__ import annotations

import argparse
import socket
import time
import uuid
from typing import BinaryIO

from chat_session import run_initiator_chat
from protocol import (
    DISCOVERY_PORT,
    PROTOCOL_VERSION,
    TCP_TIMEOUT_SECONDS,
    ConnectionClosed,
    ErrorCode,
    MessageType,
    ProtocolError,
    encode_message,
    receive_message,
    send_message,
    validate_nickname,
)


def parse_arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="LDCP/1.0 Initiator")
    parser.add_argument("--recipient", help="Nickname of the intended Recipient")
    parser.add_argument(
        "--deadline",
        type=float,
        default=30.0,
        help="Discovery request lifetime in seconds (default: 30)",
    )
    parser.add_argument(
        "--tcp-port",
        type=int,
        default=0,
        help="TCP listening port; 0 selects a free port automatically",
    )
    parser.add_argument(
        "--discovery-port",
        type=int,
        default=DISCOVERY_PORT,
        help=f"UDP discovery port (default: {DISCOVERY_PORT})",
    )
    parser.add_argument(
        "--broadcast-address",
        default="255.255.255.255",
        help="UDP broadcast address; use 127.0.0.1 for same-PC fallback testing",
    )
    parser.add_argument(
        "--broadcast-count",
        type=int,
        default=3,
        help="Number of identical UDP discovery datagrams to send (default: 3)",
    )
    return parser.parse_args()


def reject_handshake(stream: BinaryIO, code: int | ErrorCode, message: str) -> None:
    send_message(
        stream,
        MessageType.HANDSHAKE_RESPONSE,
        {"status": "REJECTED", "code": int(code), "message": message},
    )


def validate_handshake(
    stream: BinaryIO,
    *,
    request_id: str,
    recipient_nickname: str,
    local_deadline: float,
) -> str:
    """Read and validate one handshake. Returns the accepted peer nickname."""

    if time.monotonic() > local_deadline:
        reject_handshake(stream, ErrorCode.REQUEST_EXPIRED, "Discovery request expired")
        raise ProtocolError(ErrorCode.REQUEST_EXPIRED, "Discovery request expired")

    try:
        message = receive_message(stream)
    except ProtocolError as exc:
        reject_handshake(stream, exc.code, exc.message)
        raise

    if message.message_type is not MessageType.HANDSHAKE:
        reject_handshake(
            stream,
            ErrorCode.MALFORMED_MESSAGE,
            "The first TCP message must be HANDSHAKE",
        )
        raise ProtocolError(ErrorCode.MALFORMED_MESSAGE, "Expected HANDSHAKE")

    if time.monotonic() > local_deadline:
        reject_handshake(stream, ErrorCode.REQUEST_EXPIRED, "Discovery request expired")
        raise ProtocolError(ErrorCode.REQUEST_EXPIRED, "Discovery request expired")

    if message.payload["request_id"] != request_id:
        reject_handshake(stream, ErrorCode.INVALID_UUID, "Invalid request UUID")
        raise ProtocolError(ErrorCode.INVALID_UUID, "Invalid request UUID")

    peer_nickname = message.payload["nickname"]
    if peer_nickname.casefold() != recipient_nickname.casefold():
        reject_handshake(stream, ErrorCode.NICKNAME_MISMATCH, "Nickname mismatch")
        raise ProtocolError(ErrorCode.NICKNAME_MISMATCH, "Nickname mismatch")

    send_message(
        stream,
        MessageType.HANDSHAKE_RESPONSE,
        {"status": "ACCEPTED", "code": 200, "message": "Handshake accepted"},
    )
    return peer_nickname


def broadcast_discovery(
    *,
    broadcast_address: str,
    discovery_port: int,
    payload: dict[str, object],
    count: int,
) -> None:
    datagram = encode_message(MessageType.DISCOVER, payload, add_newline=False)

    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as udp_socket:
        udp_socket.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        for attempt in range(max(1, count)):
            udp_socket.sendto(datagram, (broadcast_address, discovery_port))
            print(
                f"Discovery broadcast {attempt + 1}/{max(1, count)} sent to "
                f"{broadcast_address}:{discovery_port}"
            )
            if attempt + 1 < max(1, count):
                time.sleep(0.25)


def main() -> int:
    args = parse_arguments()

    try:
        recipient_nickname = validate_nickname(
            args.recipient if args.recipient is not None else input("Recipient nickname: ")
        )
    except (ProtocolError, EOFError) as exc:
        message = exc.message if isinstance(exc, ProtocolError) else "No nickname provided"
        print(f"Configuration error: {message}")
        return 2

    if not 1 <= args.discovery_port <= 65535:
        print("Configuration error: discovery port must be between 1 and 65535")
        return 2
    if not 0 <= args.tcp_port <= 65535:
        print("Configuration error: TCP port must be between 0 and 65535")
        return 2
    if args.deadline <= 0:
        print("Configuration error: deadline must be positive")
        return 2

    request_id = str(uuid.uuid4())
    expires_at_ms = int((time.time() + args.deadline) * 1000)
    local_deadline = time.monotonic() + args.deadline

    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            listener.bind(("0.0.0.0", args.tcp_port))
            listener.listen(5)
            selected_port = listener.getsockname()[1]

            discovery_payload: dict[str, object] = {
                "version": PROTOCOL_VERSION,
                "recipient": recipient_nickname,
                "request_id": request_id,
                "expires_at": expires_at_ms,
                "tcp_port": selected_port,
            }

            print(f"TCP listener ready on port {selected_port}")
            print(f"Request UUID: {request_id}")
            print(f"Request deadline: {args.deadline:.1f} seconds")

            broadcast_discovery(
                broadcast_address=args.broadcast_address,
                discovery_port=args.discovery_port,
                payload=discovery_payload,
                count=args.broadcast_count,
            )

            while True:
                remaining = local_deadline - time.monotonic()
                if remaining <= 0:
                    print("No valid Recipient connected before the deadline.")
                    return 1

                listener.settimeout(min(1.0, remaining))
                try:
                    connection, address = listener.accept()
                except socket.timeout:
                    continue

                print(f"TCP connection received from {address[0]}:{address[1]}")
                with connection:
                    connection.settimeout(TCP_TIMEOUT_SECONDS)
                    with connection.makefile("rwb") as stream:
                        try:
                            peer_nickname = validate_handshake(
                                stream,
                                request_id=request_id,
                                recipient_nickname=recipient_nickname,
                                local_deadline=local_deadline,
                            )
                        except (ProtocolError, ConnectionClosed, OSError) as exc:
                            print(f"Handshake rejected or failed: {exc}")
                            continue

                        print(f"Handshake accepted for '{peer_nickname}'.")
                        connection.settimeout(TCP_TIMEOUT_SECONDS)
                        try:
                            run_initiator_chat(stream, peer_nickname)
                        except (ConnectionClosed, ProtocolError, OSError) as exc:
                            print(f"Chat ended: {exc}")
                        return 0

    except PermissionError:
        print("Socket permission denied. Check firewall settings or choose another port.")
        return 1
    except OSError as exc:
        print(f"Network error: {exc}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
