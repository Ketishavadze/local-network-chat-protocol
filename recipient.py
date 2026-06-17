"""LDCP Recipient application.

Listens for UDP discovery broadcasts, matches its nickname, connects to the
Initiator's source IP over TCP, sends the UUID handshake, and chats.
"""

from __future__ import annotations

import argparse
import socket
import time
import uuid

from chat_session import run_recipient_chat
from protocol import (
    DISCOVERY_PORT,
    MAX_WIRE_BYTES,
    PROTOCOL_VERSION,
    TCP_TIMEOUT_SECONDS,
    ConnectionClosed,
    MessageType,
    ProtocolError,
    decode_message,
    receive_message,
    send_message,
    validate_nickname,
)


def parse_arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="LDCP/1.0 Recipient")
    parser.add_argument("--nickname", help="Nickname recognized by this Recipient")
    parser.add_argument(
        "--discovery-port",
        type=int,
        default=DISCOVERY_PORT,
        help=f"UDP discovery port (default: {DISCOVERY_PORT})",
    )
    parser.add_argument(
        "--connect-timeout",
        type=float,
        default=5.0,
        help="TCP connection timeout in seconds (default: 5)",
    )
    parser.add_argument(
        "--handshake-delay",
        type=float,
        default=0.0,
        help="Delay before handshake; useful for demonstrating expiration",
    )
    parser.add_argument(
        "--invalid-uuid",
        action="store_true",
        help="Send a different valid UUID; useful for error-condition testing",
    )
    return parser.parse_args()


def connect_and_chat(
    *,
    initiator_ip: str,
    tcp_port: int,
    nickname: str,
    request_id: str,
    connect_timeout: float,
    handshake_delay: float,
    invalid_uuid: bool,
) -> bool:
    print(f"Connecting to Initiator at {initiator_ip}:{tcp_port}...")

    try:
        with socket.create_connection(
            (initiator_ip, tcp_port), timeout=connect_timeout
        ) as connection:
            connection.settimeout(TCP_TIMEOUT_SECONDS)
            with connection.makefile("rwb") as stream:
                if handshake_delay > 0:
                    print(f"Delaying handshake by {handshake_delay:.1f} seconds...")
                    time.sleep(handshake_delay)

                handshake_uuid = str(uuid.uuid4()) if invalid_uuid else request_id
                send_message(
                    stream,
                    MessageType.HANDSHAKE,
                    {
                        "version": PROTOCOL_VERSION,
                        "request_id": handshake_uuid,
                        "nickname": nickname,
                    },
                )

                response = receive_message(stream)
                if response.message_type is not MessageType.HANDSHAKE_RESPONSE:
                    print(f"Unexpected handshake reply: {response.message_type.value}")
                    return False

                if response.payload["status"] != "ACCEPTED":
                    print(
                        "Handshake rejected: "
                        f"[{response.payload['code']}] {response.payload['message']}"
                    )
                    return False

                print("Handshake accepted by Initiator.")
                run_recipient_chat(stream, "Initiator")
                return True

    except (ConnectionRefusedError, TimeoutError, socket.timeout) as exc:
        print(f"Could not connect to Initiator: {exc}")
        return False
    except (ConnectionClosed, ProtocolError, OSError) as exc:
        print(f"Connection ended: {exc}")
        return False


def main() -> int:
    args = parse_arguments()

    try:
        nickname = validate_nickname(
            args.nickname if args.nickname is not None else input("Your Recipient nickname: ")
        )
    except (ProtocolError, EOFError) as exc:
        message = exc.message if isinstance(exc, ProtocolError) else "No nickname provided"
        print(f"Configuration error: {message}")
        return 2

    if not 1 <= args.discovery_port <= 65535:
        print("Configuration error: discovery port must be between 1 and 65535")
        return 2
    if args.connect_timeout <= 0 or args.handshake_delay < 0:
        print("Configuration error: timeout values are invalid")
        return 2

    seen_requests: set[str] = set()

    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as udp_socket:
            udp_socket.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            udp_socket.bind(("0.0.0.0", args.discovery_port))
            print(
                f"Recipient '{nickname}' is listening for UDP discovery "
                f"messages on port {args.discovery_port}..."
            )

            while True:
                data, sender_address = udp_socket.recvfrom(MAX_WIRE_BYTES + 1)
                initiator_ip = sender_address[0]

                try:
                    message = decode_message(data)
                except ProtocolError as exc:
                    print(
                        f"Ignored malformed UDP datagram from {initiator_ip}: "
                        f"[{exc.code}] {exc.message}"
                    )
                    continue

                if message.message_type is not MessageType.DISCOVER:
                    print(f"Ignored non-discovery UDP message from {initiator_ip}")
                    continue

                payload = message.payload
                request_id = payload["request_id"]
                if request_id in seen_requests:
                    continue

                if payload["recipient"].casefold() != nickname.casefold():
                    print(
                        f"Ignored request for nickname '{payload['recipient']}' "
                        f"from {initiator_ip}"
                    )
                    continue

                seen_requests.add(request_id)

                if int(time.time() * 1000) > payload["expires_at"]:
                    print(f"Ignored expired request {request_id}")
                    continue

                print(f"Matching discovery request received from {initiator_ip}")
                print(f"Request UUID: {request_id}")

                success = connect_and_chat(
                    initiator_ip=initiator_ip,
                    tcp_port=payload["tcp_port"],
                    nickname=nickname,
                    request_id=request_id,
                    connect_timeout=args.connect_timeout,
                    handshake_delay=args.handshake_delay,
                    invalid_uuid=args.invalid_uuid,
                )
                return 0 if success else 1

    except KeyboardInterrupt:
        print("\nRecipient stopped by user.")
        return 0
    except PermissionError:
        print("Socket permission denied. Check firewall settings or choose another port.")
        return 1
    except OSError as exc:
        print(f"Network error: {exc}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
