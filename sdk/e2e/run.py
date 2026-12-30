#!/usr/bin/env python3
"""Runs the example shop behind a real restate-server, and checks what comes out.

Usage: run.py SHOP RESTATE_SERVER, both executables. What they write stays in a temporary directory.
"""
import json, os, re, signal, socket, subprocess, sys, tempfile, time, urllib.error, urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
shop_binary, server_binary = map(os.path.abspath, sys.argv[1:3])
work = tempfile.mkdtemp(prefix="shop-e2e-")
direct = urllib.request.build_opener(urllib.request.ProxyHandler({}))
running = []

def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]

INGRESS, ADMIN, NODE, PROXY = (free_port() for _ in range(4))
SDK = 9080

def start(name, *command, **env):
    log = open(os.path.join(work, name + ".log"), "ab")
    running.append(subprocess.Popen(command, stdout=log, stderr=log, cwd=work, env={**os.environ, **env}))
    return running[-1]

def request(port, path, body=None, method="POST"):
    data = None if body is None else body.encode() if isinstance(body, str) else json.dumps(body).encode()
    asked = urllib.request.Request(f"http://127.0.0.1:{port}{path}", data, {"content-type": "application/json", "accept": "application/json"}, method=method)
    try:
        with direct.open(asked, timeout=15) as response: status, text = response.status, response.read()
    except urllib.error.HTTPError as error: status, text = error.code, error.read()
    try: return status, json.loads(text) if text else None
    except ValueError: return status, text.decode()

def eventually(what, check, seconds=20):
    until = time.time() + seconds
    while True:
        try: found = check()
        except OSError: found = None
        if found: return found
        if time.time() > until: raise AssertionError(f"never: {what}")
        time.sleep(0.1)

def expect(what, got, wanted):
    if got != wanted: raise AssertionError(f"{what}: {got}, not {wanted}")
    print(f"ok  {what}")

def log_of_shop(): return open(os.path.join(work, "shop.log")).read()

def order(id, item="book", cents=1500): return {"id": id, "item": item, "cents": cents}

def ask_for_approval(id):
    status, sent = request(INGRESS, "/Shop/checkout/send", order(id, cents=200_000))
    assert status == 202, sent
    asked = eventually(f"asks to approve {id}", lambda: re.search(rf"approve {id}\? (\S+)", log_of_shop()))
    # Until it waits for the answer.
    eventually("suspends", lambda: "suspended" in str(request(ADMIN, "/query", {"query": f"select status from sys_invocation where id = '{sent['invocationId']}'"})))
    return sent["invocationId"], asked[1]

def outcome(invocation): return request(INGRESS, f"/restate/invocation/{invocation}/attach", method="GET")

def main():
    shop = start("shop", shop_binary)
    start("as_v7", sys.executable, os.path.join(HERE, "as_v7.py"), str(PROXY), str(SDK))
    start("server", server_binary, "--node-name", "one", RESTATE_BASE_DIR=os.path.join(work, "data"),
          RESTATE_BIND_ADDRESS=f"127.0.0.1:{NODE}", RESTATE_INGRESS__BIND_ADDRESS=f"127.0.0.1:{INGRESS}", RESTATE_ADMIN__BIND_ADDRESS=f"127.0.0.1:{ADMIN}")
    eventually("the shop is up", lambda: request(SDK, "/health", method="GET")[0] == 200)
    eventually("the server takes the shop", lambda: request(ADMIN, "/deployments", {"uri": f"http://127.0.0.1:{PROXY}", "use_http_11": True})[0] == 201, 60)
    eventually("the server is ready", lambda: request(INGRESS, "/Stock/book/left")[0] == 200)

    expect("an object keeps its state", request(INGRESS, "/Stock/book/add", 3), (200, 3))
    expect("an order goes through", request(INGRESS, "/Shop/checkout", order("1")), (200, "payment-1"))
    expect("and takes one from the stock", request(INGRESS, "/Stock/book/left"), (200, 2))
    expect("sold out", request(INGRESS, "/Shop/checkout", order("2", "pen"))[0], 410)
    expect("what isn't an order is refused", request(INGRESS, "/Shop/checkout", '{"id":')[0], 400)

    request(INGRESS, "/Stock/nothing/add", 1)
    expect("a charge is refused", request(INGRESS, "/Shop/checkout", order("3", "nothing"))[0], 402)
    eventually("what was reserved is given back", lambda: request(INGRESS, "/Stock/nothing/left") == (200, 1))
    expect("and the money, once", log_of_shop().count("refund 3\n"), 1)

    invocation, approval = ask_for_approval("4")
    shop.send_signal(signal.SIGKILL)
    shop.wait()
    request(INGRESS, f"/restate/awakeables/{approval}/resolve", True)
    time.sleep(0.5)
    start("shop", shop_binary)
    expect("the shop dies, and the order goes on where it was", outcome(invocation), (200, "payment-4"))
    expect("nothing is done twice", (log_of_shop().count("approve 4?"), log_of_shop().count(" for 4,")), (1, 1))

    invocation, approval = ask_for_approval("5")
    request(INGRESS, f"/restate/awakeables/{approval}/resolve", False)
    expect("not approved", outcome(invocation)[0], 403)

    invocation, approval = ask_for_approval("6")
    request(ADMIN, f"/invocations/{invocation}/cancel", method="PATCH")
    expect("cancelled", outcome(invocation)[0], 409)
    expect("and never charged", " for 6," in log_of_shop(), False)
    expect("two of three are sold", request(INGRESS, "/Stock/book/left"), (200, 1))

try: main()
except BaseException as error:
    print(f"BAD {error}\nsee the logs in {work}")
    sys.exit(1)
finally:
    for process in running: process.kill()
