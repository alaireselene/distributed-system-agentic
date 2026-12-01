"""Run one of the three terminals for the live Authentication demo."""

import argparse
import re
import time

import httpx
import uvicorn
from fastapi import FastAPI, Request

from agent_auth.local import IDENTITY_PORT, LOOPBACK, TASK_PORT, local_credentials, local_identity, local_task_api


def table(title: str) -> None:
    print(f"\n  {title}\n", flush=True)
    print("  Mã ca  | HTTP | Thao tác          | Kết quả", flush=True)
    print("  -------+------+-------------------+-----------------------------------------------", flush=True)


def row(run_id: str, status: int | str, action: str, outcome: str) -> None:
    print(f"  {run_id:<6} | {status:<4} | {action:<17} | {outcome}", flush=True)


def serve_with_log(app: FastAPI, port: int) -> None:
    actions = {
        "/oauth/token": "POST /oauth/token",
        "/.well-known/jwks.json": "GET JWKS",
        "/tasks": "POST /tasks",
    }
    outcomes = {
        200: "Công bố khóa công khai",
        400: "Identity từ chối yêu cầu cấp token",
        401: "Token thiếu hoặc không hợp lệ",
        403: "Thiếu quyền thao tác",
        503: "Chưa lấy được khóa công khai",
    }

    @app.middleware("http")
    async def log_request(request: Request, call_next):
        response = await call_next(request)
        action = actions.get(request.url.path)
        if action:
            run_id = request.headers.get("X-Demo-Case", "")
            if not re.fullmatch(r"R[0-9]{2}", run_id):
                run_id = "—"
            outcome = getattr(request.state, "demo_detail", outcomes.get(response.status_code, "Xem mã HTTP"))
            # A token can carry third-party strings. Keep the terminal free of control characters.
            outcome = "".join(char for char in outcome if char.isprintable())[:100]
            row(run_id, response.status_code, action, outcome)
        return response

    uvicorn.run(app, host=LOOPBACK, port=port, access_log=False, log_level="warning")


def run_client(issuer: str, resource: str, credentials: dict[str, str], *, automatic: bool) -> None:
    with httpx.Client(timeout=4, trust_env=False) as client:
        for base in (issuer, resource):
            deadline = time.monotonic() + 8
            while True:
                try:
                    client.get(f"{base}/openapi.json").raise_for_status()
                    break
                except httpx.RequestError:
                    if time.monotonic() >= deadline:
                        raise
                    time.sleep(0.2)

        cases = (
            ("instructor", "task:issue", resource, 200, "Instructor giao việc", "API chấp nhận", False),
            ("student", "task:read", resource, 403, "Student thử giao việc", "Token đúng, thiếu task:issue", False),
            ("instructor", "task:issue", f"{resource}/other-service", 401,
             "Instructor dùng token của API khác", "Sai audience", False),
            ("instructor", "task:issue", resource, 401, "Instructor dùng token hết hạn", "Token đã hết hạn", True),
        )
        for number, (agent, scope, audience, expected, title, reason, expire) in enumerate(cases, 1):
            run_id = f"R{number:02}"
            if not automatic:
                input(f"\n  {run_id} · {title}. Nhấn Enter để chạy. ")
            row(run_id, "→", "Client → Identity", f"Xin token cho {agent} ({scope})")
            issued = client.post(
                f"{issuer}/oauth/token",
                auth=(agent, credentials[agent]),
                data={"grant_type": "client_credentials", "resource": audience, "scope": scope},
                headers={"X-Demo-Case": run_id},
            )
            issued.raise_for_status()
            grant = issued.json()
            row(run_id, issued.status_code, "Identity → Client", f"Nhận JWT, hạn {grant['expires_in']} giây")
            if expire:
                row(run_id, "—", "Chờ hết hạn", f"Đợi {grant['expires_in']} giây")
                time.sleep(grant["expires_in"])
            row(run_id, "→", "Client → Resource", "Gửi yêu cầu giao việc kèm token")
            result = client.post(
                f"{resource}/tasks",
                headers={"Authorization": f"Bearer {grant['access_token']}", "X-Demo-Case": run_id},
            )
            if result.status_code != expected:
                raise RuntimeError(f"{run_id}: mong đợi HTTP {expected}, nhận HTTP {result.status_code}")
            row(run_id, result.status_code, "Resource → Client", reason)
        print("\n  Đạt 4/4 ca.\n", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("role", choices=("identity", "resource", "client"))
    parser.add_argument("--auto", action="store_true", help="Run client cases without waiting for Enter")
    parser.add_argument("--identity-port", type=int, default=IDENTITY_PORT)
    parser.add_argument("--resource-port", type=int, default=TASK_PORT)
    args = parser.parse_args()
    if not all(1 <= port <= 65535 for port in (args.identity_port, args.resource_port)):
        parser.error("Ports must be between 1 and 65535")
    if args.identity_port == args.resource_port:
        parser.error("Identity and Resource Server must use different ports")
    issuer = f"http://{LOOPBACK}:{args.identity_port}"
    resource = f"http://{LOOPBACK}:{args.resource_port}"
    if args.role == "resource":
        table(f"RESOURCE SERVER   {resource}")
        serve_with_log(local_task_api(issuer, resource), args.resource_port)
        return

    try:
        credentials = local_credentials()
    except ValueError as error:
        parser.error(str(error))
    if args.role == "identity":
        table(f"IDENTITY SERVER   {issuer}")
        serve_with_log(local_identity(issuer, resource, credentials, token_lifetime=6), args.identity_port)
    else:
        table("CLIENT   Xin token rồi gọi API giao việc")
        run_client(issuer, resource, credentials, automatic=args.auto)


if __name__ == "__main__":
    main()
