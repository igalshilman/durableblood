#!/usr/bin/env python3
"""What `make try` tells of what `blood test` says."""
import os, sys, tempfile
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "template"))
sys.dont_write_bytecode = True
from service import told, unreached

SAID = """query-v2 test scope=reaching
invoice.it works (depth 0, Direct) native
  pass cases=1
durable ran: Invoice.pay, charge
()

invoice.a thing that never is (depth 0, Direct) native
  fail cases=1: blood failure: assert failed in durable:durable.Stories.fail (sdk/laws.blood:214)
in none of 5 stories: it flies

  rerun: blood test 'invoice.a thing that never is' --engine native
invoice.it is paid (depth 0, Direct) native
  fail cases=1: durable ran: Invoice.pay, charge
not always: it is paid
  handler: charge(5)
  => fails: no
blood failure: assert failed in durable:durable.Stories.fail (sdk/laws.blood:214)
not always: it is paid

durable ran: Invoice.pay, charge
not always: it is paid
  handler: charge(5)
  => fails: no

  rerun: blood test 'invoice.it is paid' --engine native
invoice.one is two (depth 0, Direct) native
  fail cases=1: blood failure: assert failed in invoice:invoice.one is two (examples/invoice/invoice_tests.blood:80)
1 != 2

  rerun: blood test 'invoice.one is two' --engine native
invoice.it takes for ever (depth 0, Direct) native
  timeout cases=1: case timed out after 60000 ms
  rerun: blood test 'invoice.it takes for ever' --engine native --timeout='invoice.it takes for ever=120'
listed=0 picked=5 executed=5 passed=1 failed=4 skipped=0 refused=0
"""

WANTED = [
    '\ntest "a thing that never is"\nin none of 5 stories: it flies',
    '\ntest "it is paid"\nnot always: it is paid\n  handler: charge(5)\n  => fails: no',
    '\ntest "one is two"\nblood failure: assert failed in invoice:invoice.one is two (examples/invoice/invoice_tests.blood:80)\n1 != 2',
    '\ntest "it takes for ever"\ncase timed out after 60000 ms. Make the input smaller, set other bounds of `Start` to 0, or see "Long workflows" in AGENTS.md',
    "listed=0 picked=5 executed=5 passed=1 failed=4 skipped=0 refused=0",
]

if told(SAID) != WANTED: sys.exit("template/service.py tells " + "\n".join(told(SAID)))

# What the tests of another service get to doesn't count here.
SHOP = """query-v2 test scope=reaching
shop.a book is sold (depth 0, Direct) native
  pass cases=1
durable ran: Shop.checkout, Stock.reserve, charge, ask
transfer.money moves (depth 0, Direct) native
  pass cases=1
durable ran: Stock.add, refund
"""

UNREACHED = [
    "examples/shop: no test gets to refund",
    "examples/shop: no test gets to Stock.add",
    "examples/shop: no test gets to Shop.recall",
    "examples/shop: no test gets to Stock.left",
]

if sorted(unreached("examples/shop", SHOP)) != sorted(UNREACHED): sys.exit("template/service.py tells " + "\n".join(unreached("examples/shop", SHOP)))

# A request that a story asks for is still one that no test may have looked at.
with tempfile.TemporaryDirectory() as home:
    def write(name, text):
        with open(os.path.join(home, name), "w") as file: file.write(text)
    write("package.blood", 'Package { name: "mail" }')
    write("main.blood", "@derive(durable.Act)\npub fn tell(id: str, once: str) -> durable.Request<durable.Nothing> { durable.post(\"http://mail\", id, once) }\n")
    said = "mail.it is told (depth 0, Direct) native\n  pass cases=1\ndurable ran: tell\n"
    os.chdir(home)
    write("workspace.blood", 'Workspace { members: ["."] }')
    write("main_tests.blood", 'test "it is told" { }\n')
    if unreached(".", said) != ["no test looks at what tell asks the server: `tell(..).asks`"]: sys.exit(f"template/service.py tells {unreached('.', said)} of a request")
    write("main_tests.blood", 'test "it is told" { assert tell("1", "k").asks.url == "http://mail" }\n')
    if unreached(".", said): sys.exit(f"template/service.py tells {unreached('.', said)} of a request that a test looks at")
    os.chdir("/")
