#!/usr/bin/env python3
"""Runs the examples behind a real restate-server, and checks what comes out.

Usage: run.py DIRECTORY RESTATE_SERVER: where the executables of the examples are, and the server. What
they write stays in a temporary directory.
"""
import base64, collections, concurrent.futures, json, os, re, signal, socket, subprocess, sys, tempfile, time, urllib.error, urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
examples, server_binary = map(os.path.abspath, sys.argv[1:3])
work = tempfile.mkdtemp(prefix="examples-e2e-")
direct = urllib.request.build_opener(urllib.request.ProxyHandler({}))
running = []

def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]

INGRESS, ADMIN, NODE = (free_port() for _ in range(3))
PORTS = collections.defaultdict(free_port)

def start(name, *command, **env):
    log = open(os.path.join(work, name + ".log"), "ab")
    running.append(subprocess.Popen(command, stdout=log, stderr=log, cwd=work, env={**os.environ, **env}))
    return running[-1]

def start_example(name): return start(name, os.path.join(examples, name), PORT=str(PORTS[name]))

def log_of(name): return open(os.path.join(work, name + ".log")).read()

def request(port, path, body=None, method="POST"):
    data = None if body is None else body if isinstance(body, bytes) else json.dumps(body).encode()
    asked = urllib.request.Request(f"http://127.0.0.1:{port}{path}", data, {"content-type": "application/json", "accept": "application/json"}, method=method)
    try:
        with direct.open(asked, timeout=30) as response: status, text = response.status, response.read()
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
    print(f"ok  {what}", flush=True)

def call(path, body=None): return request(INGRESS, "/" + path, body)

def send(path, body):
    status, sent = call(path + "/send", body)
    assert status == 202, sent
    return sent["invocationId"]

def outcome(invocation): return request(INGRESS, f"/restate/invocation/{invocation}/attach", method="GET")
def resolve(awakeable, value): return request(INGRESS, f"/restate/awakeables/{awakeable}/resolve", value)
def cancel(invocation): return request(ADMIN, f"/invocations/{invocation}/cancel", method="PATCH")

def waits(invocation):
    """Until it waits for something from outside."""
    query = {"query": f"select status from sys_invocation where id = '{invocation}'"}
    eventually(f"{invocation} suspends", lambda: "suspended" in str(request(ADMIN, "/query", query)))
    return invocation

def id_in_log(name, pattern): return eventually(f"{pattern} in the log of {name}", lambda: re.search(pattern, log_of(name)))[1]

def at_once(*calls):
    with concurrent.futures.ThreadPoolExecutor(len(calls)) as pool: return list(pool.map(lambda c: call(*c), calls))

def shop(process):
    def order(id, item="book", cents=1500): return {"id": id, "item": item, "cents": cents}
    expect("an object keeps its state", call("Stock/book/add", 3), (200, 3))
    expect("an order goes through", call("Shop/checkout", order("1")), (200, "payment-1"))
    expect("and takes one from the stock", call("Stock/book/left"), (200, 2))
    expect("sold out", call("Shop/checkout", order("2", "pen"))[0], 410)
    expect("what isn't an order is refused", call("Shop/checkout", b'{"id":')[0], 400)

    call("Stock/nothing/add", 1)
    expect("a charge is refused", call("Shop/checkout", order("3", "nothing"))[0], 402)
    eventually("what was reserved is given back", lambda: call("Stock/nothing/left") == (200, 1))
    expect("and the money, once", log_of("shop").count("refund 3\n"), 1)

    invocation = waits(send("Shop/checkout", order("4", cents=200_000)))
    approval = id_in_log("shop", r"approve 4\? (\S+)")
    process.send_signal(signal.SIGKILL)
    process.wait()
    resolve(approval, True)
    time.sleep(0.5)
    start_example("shop")
    expect("the shop dies, and the order goes on where it was", outcome(invocation), (200, "payment-4"))
    expect("nothing is done twice", (log_of("shop").count("approve 4?"), log_of("shop").count(" for 4,")), (1, 1))

    invocation = waits(send("Shop/checkout", order("5", cents=200_000)))
    resolve(id_in_log("shop", r"approve 5\? (\S+)"), False)
    expect("not approved", outcome(invocation)[0], 403)

    invocation = waits(send("Shop/checkout", order("6", cents=200_000)))
    cancel(invocation)
    expect("cancelled", outcome(invocation)[0], 409)
    expect("and never charged", " for 6," in log_of("shop"), False)

    results = at_once(*(("Shop/checkout", order(str(n))) for n in range(10, 15)))
    expect("five want the last one", sorted(status for status, _ in results), [200, 410, 410, 410, 410])

def transfer(_):
    def run(source, to, cents): return "Transfer/run", {"from": source, "to": to, "cents": cents}
    for account in ("ann", "bob"):
        call(f"Account/{account}/open")
        expect(f"{account} has 100", call(f"Account/{account}/deposit", 100), (200, 100))
    expect("a transfer goes through", call(*run("ann", "bob", 30))[0], 200)
    expect("not enough money", call(*run("ann", "bob", 71))[0], 402)
    expect("fraud", call(*run("ann", "mallory", 1))[0], 403)
    expect("nobody is there", call(*run("ann", "nobody", 1))[0], 404)
    at_once(*(run(*(("ann", "bob") if n % 2 else ("bob", "ann")), 10 + n) for n in range(10)))
    eventually("as much money as before", lambda: sum(call(f"Account/{who}/balance")[1] for who in ("ann", "bob")) == 200)
    expect("as much money as before", True, True)

def signup(_):
    invocation = waits(send("Signup/run", "ann@example.com"))
    resolve(id_in_log("signup", r"Is this you\? (\S+),"), None)
    expect("who clicks is welcome", outcome(invocation), (200, True))
    expect("with one mail each", (log_of("signup").count("Is this"), log_of("signup").count("Welcome")), (1, 1))

def lock(_):
    names = [f"job{n}" for n in range(6)]
    results = at_once(*(("Job/run", name) for name in names))
    expect("everybody gets the lock", [status for status, _ in results], [200] * 6)
    lines = [line for line in log_of("lock").splitlines() if line.startswith("job")]
    expect("one at a time", [lines[n + 1] for n in range(0, 12, 2)], [lines[n].replace("begins", "is finished") for n in range(0, 12, 2)])

    expect("who gives no id is refused, and blocks nobody", call("Lock/printer/acquire", "somebody")[0], 400)
    # Somebody has it whom the test invents: an id of an invocation that never was.
    somebody = "sign_1" + base64.urlsafe_b64encode(bytes(range(28))).decode().rstrip("=")
    expect("somebody takes it", call("Lock/printer/acquire", somebody)[0], 200)
    waiting = [waits(send("Job/run", name)) for name in ("one", "two")]
    cancel(waiting[0])
    expect("one gives up", outcome(waiting[0])[0], 409)
    call("Lock/printer/release", somebody)
    expect("and the next has it", outcome(waiting[1])[0], 200)

def agent(_):
    expect("the model answers", call("Chat/a/say", "hello"), (200, "You said: hello"))

def main():
    start("server", server_binary, "--node-name", "one", RESTATE_BASE_DIR=os.path.join(work, "data"),
          RESTATE_BIND_ADDRESS=f"127.0.0.1:{NODE}", RESTATE_INGRESS__BIND_ADDRESS=f"127.0.0.1:{INGRESS}", RESTATE_ADMIN__BIND_ADDRESS=f"127.0.0.1:{ADMIN}")
    checks = [shop, transfer, signup, lock, agent]
    processes = [start_example(check.__name__) for check in checks]
    for name in [check.__name__ for check in checks]:
        start(name + "-proxy", sys.executable, os.path.join(HERE, "as_v7.py"), str(PORTS[name + "-proxy"]), str(PORTS[name]))
        eventually(f"{name} is up", lambda: request(PORTS[name], "/health", method="GET")[0] == 200)
        eventually(f"the server takes {name}", lambda: request(ADMIN, "/deployments", {"uri": f"http://127.0.0.1:{PORTS[name + '-proxy']}", "use_http_11": True})[0] == 201, 60)
    eventually("the server is ready", lambda: call("Stock/book/left")[0] == 200)
    for check, process in zip(checks, processes): check(process)

try: main()
except BaseException as error:
    print(f"BAD {error}\nsee the logs in {work}")
    sys.exit(1)
finally:
    for process in running: process.kill()
