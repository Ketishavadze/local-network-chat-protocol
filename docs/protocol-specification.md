# Local Discovery Chat Protocol (LDCP/1.0)

**Author:** Replace with your full name  
**Course:** Replace with your course name  
**Submission date:** 15 June 2026

## 1. Overview

The Local Discovery Chat Protocol (LDCP/1.0) is a custom application-layer protocol for discovering and communicating with a named user on an IPv4 local network. It combines UDP broadcast discovery with a reliable TCP connection. A randomly generated UUID connects the discovery request to the later TCP handshake.

LDCP supports:

- discovery of a Recipient by nickname;
- request expiration using a deadline;
- establishment of a TCP connection using the UDP sender's IP address;
- UUID and nickname verification;
- stop-and-wait text communication;
- explicit acknowledgements;
- clean connection termination;
- structured error reporting.

## 2. Design goals

1. **Correctness:** A TCP connection is accepted only for the intended, unexpired request.
2. **Clarity:** Every message begins with an explicit message-type prefix.
3. **Reliability:** Chat data is exchanged over TCP.
4. **Simple parsing:** All fields are represented as UTF-8 JSON objects.
5. **Deterministic flow:** Only one text message may be awaiting acknowledgement.
6. **Extensibility:** A version field permits future protocol changes.
7. **Useful failures:** Rejections and errors contain numeric codes and explanations.

## 3. Relationship to existing protocols

LDCP applies ideas found in established application-layer protocols. HTTP uses explicit request/response semantics and status codes. SMTP and FTP use commands followed by replies. LDCP similarly uses named message types, numeric response codes, and well-defined state transitions. UDP is used only for lightweight local discovery, while TCP is used for reliable ordered delivery after discovery.

## 4. Roles

### 4.1 Initiator

The Initiator:

1. chooses the intended Recipient nickname;
2. creates a UUID and deadline;
3. opens a TCP listening socket;
4. broadcasts a UDP `DISCOVER` message;
5. accepts a TCP connection;
6. validates the Recipient's handshake;
7. sends the first text message;
8. participates in alternating communication;
9. closes the connection.

### 4.2 Recipient

The Recipient:

1. listens on the UDP discovery port;
2. checks whether the requested nickname matches its local nickname;
3. obtains the Initiator IP from the UDP source address;
4. connects to the advertised TCP port;
5. returns the request UUID in a handshake;
6. waits for acceptance or rejection;
7. participates in alternating communication.

## 5. Transport and ports

| Purpose | Transport | Port |
|---|---|---|
| Discovery | UDP/IPv4 broadcast | 37020 by default |
| Chat connection | TCP/IPv4 | Dynamically selected or manually configured by Initiator |

The Initiator's TCP listener is created before the discovery datagram is sent. This prevents a fast Recipient from attempting to connect before the TCP server is ready.

## 6. Encoding and framing

All protocol data is encoded in UTF-8.

General message format:

```text
TYPE|JSON_OBJECT
```

For TCP, every message ends with a line-feed byte (`\n`). The maximum complete wire message is 4096 bytes. UDP discovery uses one complete datagram and may omit the newline.

Example TCP message:

```text
TEXT|{"body":"Hello","sequence":1}\n
```

TCP does not preserve message boundaries. Therefore, the implementation reads one newline-delimited record at a time rather than assuming that one call to `recv()` equals one complete message.

## 7. Data rules

| Item | Rule |
|---|---|
| Protocol version | Exactly `LDCP/1.0` |
| Nickname | 1-32 Unicode characters after trimming |
| Nickname comparison | Case-insensitive using Unicode case folding |
| UUID | Standard textual UUID format |
| Text body | 1-2048 Unicode characters |
| TCP port | Integer from 1 through 65535 |
| Expiration | Unix epoch time in milliseconds |
| Sequence number | Positive integer beginning at 1 |
| Maximum wire size | 4096 bytes |

## 8. Message definitions

### 8.1 DISCOVER

Transport: UDP broadcast.

```text
DISCOVER|{"expires_at":1781503200000,"recipient":"nini","request_id":"550e8400-e29b-41d4-a716-446655440000","tcp_port":50000,"version":"LDCP/1.0"}
```

| Field | Type | Description |
|---|---|---|
| `version` | string | Protocol version |
| `recipient` | string | Intended Recipient nickname |
| `request_id` | string | Random UUID identifying this request |
| `expires_at` | integer | Expiration as Unix milliseconds |
| `tcp_port` | integer | Initiator TCP listening port |

The Initiator IP address is not placed in the JSON. The Recipient obtains it from the source address returned by UDP `recvfrom()`.

### 8.2 HANDSHAKE

The Recipient sends this as the first TCP message.

```text
HANDSHAKE|{"nickname":"nini","request_id":"550e8400-e29b-41d4-a716-446655440000","version":"LDCP/1.0"}
```

| Field | Type | Description |
|---|---|---|
| `version` | string | Protocol version |
| `request_id` | string | UUID copied from `DISCOVER` |
| `nickname` | string | Recipient's local nickname |

### 8.3 HANDSHAKE_RESPONSE

Accepted:

```text
HANDSHAKE_RESPONSE|{"code":200,"message":"Handshake accepted","status":"ACCEPTED"}
```

Rejected:

```text
HANDSHAKE_RESPONSE|{"code":401,"message":"Invalid request UUID","status":"REJECTED"}
```

| Field | Type | Description |
|---|---|---|
| `status` | string | `ACCEPTED` or `REJECTED` |
| `code` | integer | Numeric result code |
| `message` | string | Human-readable explanation |

### 8.4 TEXT

```text
TEXT|{"body":"Hello","sequence":1}
```

| Field | Type | Description |
|---|---|---|
| `sequence` | integer | Sender-local increasing sequence number |
| `body` | string | Text content |

### 8.5 TEXT_RESPONSE

```text
TEXT_RESPONSE|{"reply_to":1,"status":"RECEIVED"}
```

| Field | Type | Description |
|---|---|---|
| `reply_to` | integer | Sequence number being acknowledged |
| `status` | string | Exactly `RECEIVED` |

### 8.6 CLOSE

```text
CLOSE|{"reason":"USER_REQUEST"}
```

### 8.7 CLOSE_RESPONSE

```text
CLOSE_RESPONSE|{"status":"CLOSED"}
```

### 8.8 ERROR

```text
ERROR|{"code":400,"message":"Malformed message"}
```

## 9. Response and error codes

| Code | Meaning |
|---:|---|
| 200 | Successful operation or accepted handshake |
| 400 | Malformed message or wrong initial message type |
| 401 | UUID is valid in form but does not match the request |
| 403 | Recipient nickname does not match |
| 408 | Discovery request expired |
| 409 | Message is invalid in the current state or has a wrong sequence |
| 413 | Message exceeds the maximum wire size |
| 422 | Field value or type is invalid |
| 500 | Internal protocol error |
| 505 | Unsupported protocol version |

## 10. Handshake validation

The Initiator accepts a handshake only when all conditions are true:

1. the first TCP message is `HANDSHAKE`;
2. the version is `LDCP/1.0`;
3. the UUID has valid syntax;
4. the UUID equals the active discovery request UUID;
5. the local monotonic deadline has not passed;
6. the nickname equals the intended nickname under case-insensitive comparison.

The absolute `expires_at` value helps the Recipient discard stale broadcasts. The Initiator's monotonic timer is authoritative because it is not affected by wall-clock adjustments during the request.

## 11. Communication semantics

The assignment uses the term simplex while also requiring a response to each message. Strict simplex communication permits only one direction and could not meet the response requirement. LDCP therefore implements **controlled half-duplex stop-and-wait communication**:

- the Initiator sends the first `TEXT`;
- the Recipient sends `TEXT_RESPONSE`;
- the Recipient may then send one `TEXT`;
- the Initiator sends `TEXT_RESPONSE`;
- the process repeats;
- no participant may send another `TEXT` while its previous `TEXT` remains unacknowledged.

This preserves one active sending direction at a time while still allowing required responses.

## 12. Communication workflow

```mermaid
sequenceDiagram
    participant I as Initiator
    participant R as Recipient
    I->>I: Open TCP listener
    I-->>R: UDP DISCOVER
    R->>R: Match nickname and check expiry
    R->>I: TCP connect using UDP source IP
    R->>I: HANDSHAKE(UUID, nickname)
    I->>I: Validate UUID, nickname, deadline
    I->>R: HANDSHAKE_RESPONSE(ACCEPTED)
    I->>R: TEXT(sequence=1)
    R->>I: TEXT_RESPONSE(reply_to=1)
    R->>I: TEXT(sequence=1)
    I->>R: TEXT_RESPONSE(reply_to=1)
    I->>R: CLOSE
    R->>I: CLOSE_RESPONSE
```

## 13. Initiator state machine

```mermaid
stateDiagram-v2
    [*] --> TCP_LISTENING
    TCP_LISTENING --> DISCOVERY_SENT
    DISCOVERY_SENT --> WAITING_FOR_CONNECTION
    WAITING_FOR_CONNECTION --> VERIFYING_HANDSHAKE: TCP accepted
    WAITING_FOR_CONNECTION --> CLOSED: deadline expired
    VERIFYING_HANDSHAKE --> WAITING_FOR_CONNECTION: rejected candidate
    VERIFYING_HANDSHAKE --> READY_TO_SEND: accepted
    READY_TO_SEND --> WAITING_FOR_TEXT_ACK: send TEXT
    WAITING_FOR_TEXT_ACK --> WAITING_FOR_PEER_TEXT: receive TEXT_RESPONSE
    WAITING_FOR_PEER_TEXT --> READY_TO_SEND: receive TEXT and acknowledge
    READY_TO_SEND --> CLOSING: send CLOSE
    WAITING_FOR_PEER_TEXT --> CLOSED: receive CLOSE
    CLOSING --> CLOSED: receive CLOSE_RESPONSE
```

## 14. Recipient state machine

```mermaid
stateDiagram-v2
    [*] --> UDP_LISTENING
    UDP_LISTENING --> UDP_LISTENING: nickname does not match
    UDP_LISTENING --> CONNECTING: matching DISCOVER
    CONNECTING --> HANDSHAKE_SENT: TCP established
    CONNECTING --> UDP_LISTENING: connection failed
    HANDSHAKE_SENT --> WAITING_FOR_HANDSHAKE_RESPONSE
    WAITING_FOR_HANDSHAKE_RESPONSE --> CLOSED: rejected
    WAITING_FOR_HANDSHAKE_RESPONSE --> WAITING_FOR_TEXT: accepted
    WAITING_FOR_TEXT --> READY_TO_SEND: receive TEXT and acknowledge
    READY_TO_SEND --> WAITING_FOR_TEXT_ACK: send TEXT
    WAITING_FOR_TEXT_ACK --> WAITING_FOR_TEXT: receive TEXT_RESPONSE
    WAITING_FOR_TEXT --> CLOSED: receive CLOSE
    READY_TO_SEND --> CLOSING: send CLOSE
    CLOSING --> CLOSED: receive CLOSE_RESPONSE
```

## 15. Error handling

- A discovery message for another nickname is silently ignored except for local diagnostic output.
- Malformed UDP datagrams are ignored because UDP has no established peer session.
- A malformed first TCP message receives a rejected handshake response.
- A wrong UUID receives code 401.
- A late handshake receives code 408 when possible.
- An unsupported version receives code 505.
- An unexpected message type during chat receives code 409.
- An incorrect sequence number receives code 409.
- An oversized or invalid field receives code 413 or 422.
- Socket timeout, reset, or unexpected EOF ends the session and is reported locally.
- Duplicate UDP broadcasts use the same UUID; the Recipient remembers seen UUIDs and ignores duplicates.

## 16. Assumptions and limitations

1. Both applications use IPv4.
2. Both devices are normally on the same local network.
3. The LAN and host firewalls permit UDP broadcasts and the selected TCP port.
4. Only one Recipient is accepted for each request.
5. Messages are text only; files and multimedia are not supported.
6. Messages are not encrypted.
7. A UUID identifies a request but does not authenticate a person.
8. A malicious LAN participant could observe, forge, or modify traffic.
9. The protocol has no permanent accounts, central server, or message history.
10. IPv6 multicast and NAT traversal are outside LDCP/1.0's scope.
11. UDP delivery is not guaranteed. The implementation sends the same discovery UUID several times to reduce accidental loss.

## 17. Test scenarios

| Test | Expected result |
|---|---|
| Matching nickname and UUID | Handshake accepted and chat starts |
| Different nickname | Recipient ignores discovery |
| Different UUID | Initiator rejects with code 401 |
| Delayed handshake beyond deadline | Initiator rejects or closes as expired |
| Invalid JSON | Protocol error or ignored UDP datagram |
| Unsupported version | Code 505 |
| Empty or oversized text | Rejected locally or with protocol error |
| Incorrect sequence | Code 409 |
| `/quit` entered | CLOSE / CLOSE_RESPONSE exchange |
| Peer exits unexpectedly | Remaining peer reports lost connection |

## 18. Security considerations

LDCP/1.0 is intended for an educational trusted-LAN environment. It does not provide confidentiality, integrity protection, or identity authentication. A production version should use authenticated encryption, rate limiting, stronger peer identity, replay protection, and user authorization.

## 19. References

- RFC 768, *User Datagram Protocol*.
- RFC 9293, *Transmission Control Protocol (TCP)*.
- RFC 9110, *HTTP Semantics*.
- RFC 5321, *Simple Mail Transfer Protocol*.
- RFC 959, *File Transfer Protocol*.
