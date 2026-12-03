# PANTRYPROOF_LENG_T09_REAL_PROCESSING_HTTP_SERVICE_RESULT_01

**Status:** Proposed interface for Tai’s review. Implementation starts once Tai and Leng agree on the wire contract.

## Proposed source scope

- `pipeline/real_receipt_http_service_v1.py` would contain bounded HTTP admission, the processor interface, response validation, and the `python -m pipeline.real_receipt_http_service_v1` development entry point.
- `tests/test_real_receipt_http_service_v1.py` would contain focused, in-memory tests that use generated images and processor stubs.

The service would use the existing Receipt Presentation V1 conformance decoder in `LIVE` mode and the project’s Pillow installation for image validation. The service would bind to `127.0.0.1` and operate without inventory access. [V1 conformance decoder](../pipeline/presentation_v1/conformance.py) · [Windows package list](ocr-windows-packages.txt)

## Proposed wire contract for Tai

| Decision | Proposal |
| --- | --- |
| Method and route | Synchronous HTTP/1.1 `POST /receipt/v1/presentation`. The URI has no query string. |
| Image | One raw PNG or JPEG body with matching `Content-Type: image/png` or `image/jpeg`. A fixed `Content-Length` is required. The body limit is 8,388,608 bytes. A single frame is allowed, up to 8,192 pixels per side and 20,000,000 pixels total. |
| Identity | Send `X-PantryProof-Request-Id` and `X-PantryProof-Image-Id` once each. IDs are opaque ASCII matching `[A-Za-z0-9][A-Za-z0-9._-]{0,95}` and must satisfy the V1 privacy rules. Create a fresh request ID for each submission. Keep the image ID associated with the selected image. The server keeps the admitted ID pair as the expected response context for that request. |
| Authentication | `Authorization: Bearer <token>`, with a 64-character lowercase hexadecimal token supplied out of band. The server compares the token in constant time before reading the declared image body. |
| Response | A complete V1 envelope uses `Content-Type: application/json`, strict UTF-8, `Content-Length`, `Cache-Control: no-store`, and both request/image ID headers. The JSON envelope IDs must independently match the received IDs. The JSON size limit is 1,048,576 bytes. Each connection carries one request and closes after the reply. |
| Deadline and cancellation | Allow 5 seconds for ingress and 30 seconds total from server acceptance through response write. Use an Android call deadline of 35 seconds. If the caller cancels, close the connection and discard that request’s result. The service signals cooperative cancellation on observed disconnect or expiry and discards late results. |

The proposal reuses D01-B04’s raw image body, bearer token form, ID headers, JSON response type, and one-request connection. JPEG also covers the Android capture file format. [D01 fake transport](../tests/s04_fake_service/harness.py) · [Android capture store](../mobile/android/app/src/main/java/com/pantryproof/prototype/image/ReceiptCaptureStore.kt)

## Proposed transport mapping

| Wire result | Android handling |
| --- | --- |
| `200` with a valid V1 envelope | Use the typed V1 outcome. Compare both response IDs with the locally retained pair before applying the result. |
| `503` with a valid V1 `PROCESSING_UNAVAILABLE` envelope | Surface processor unavailability. A service without a configured processor uses `AVAILABILITY` / `PROCESSOR_NOT_AVAILABLE`, with `retryable: false`. |
| `400`, `403`, `404`, `405`, `408`, `413`, `415` with an empty body | Treat these as request or transport errors. They represent malformed request/image or IDs, authentication failure, wrong route, wrong method, ingress timeout, size limits, and unsupported media or encoding, respectively. |
| Empty `503`, `500`, or `504` | Treat as busy, processing failure, or processing timeout, respectively. An invalid or mismatched processor envelope maps to `500`. |
| Disconnect, malformed or mismatched response, or client deadline | Treat as a transport failure. A locally cancelled or superseded request does not update the active receipt. |

## Proposed processor and launch configuration

`ReceiptProcessor` would be a synchronous callable receiving an immutable request with `request_id`, `image_id`, `content_type`, and `encoded_image`, plus a context with the absolute monotonic deadline and a cancellation signal. It returns strict V1 JSON as `bytes`. It may raise `ProcessorUnavailable` or acknowledge cancellation. It must cooperate with cancellation and release its image and output references after the call. The service invokes it once per admitted HTTP request with no automatic retry. A processing call that continues after expiry retains its worker slot until it exits.

The development entry point would read `PANTRYPROOF_RECEIPT_TOKEN` and accept an optional `--port` with default `8765`. It would start in typed unavailable mode. An approved Python bootstrap would inject the genuine processor when the native runtime and V1 producer are ready.

## Verification and integration dependencies

The focused tests would cover authentication before body consumption, invalid IDs and HTTP framing, encoded and decoded image limits, invalid images, one processor call per admitted request, both response ID mismatches, rejection of fixture-mode output, and an independently validated unavailable envelope. The tests and listener require separate execution authorization.

After interface agreement, T09 can be implemented independently. Genuine Android integration requires the T07 native runtime, the T08 V1 producer, the Android transport adapter, and approval to run and measure the loopback integration.
