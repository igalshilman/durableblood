#!/usr/bin/env python3
"""What `make try` tells of what `blood test` says."""
import sys
from service import told, unreached

SAID = """query-v2 test scope=reaching
invoice.it works (depth 0, Direct) native
  pass cases=1
sdk/explore.blood:148: durable ran: Invoice.pay, charge
()

invoice.a thing that never is (depth 0, Direct) native
  fail cases=1: blood failure: assert failed in std.test.fail_msg#cde#429 (std/asserts.blood:5)
"in none of 5 stories: it flies" != ""

  rerun: blood test 'invoice.a thing that never is' --engine native
invoice.it is paid (depth 0, Direct) native
  fail cases=1: sdk/explore.blood:148: durable ran: Invoice.pay, charge
sdk/laws.blood:211: not always: it is paid
sdk/laws.blood:212:   handler: charge(5)
sdk/laws.blood:212:   => fails: no
blood failure: assert failed in std.test.fail_msg#cde#429 (std/asserts.blood:5)
"not always: it is \\"paid"… (len 1631) != ""
first diff at byte 0 (line 1, col 1)

sdk/explore.blood:148: durable ran: Invoice.pay, charge
sdk/laws.blood:211: not always: it is paid
sdk/laws.blood:212:   handler: charge(5)
sdk/laws.blood:212:   => fails: no
blood failure: assert failed in std.test.fail_msg#cde#429 (std/asserts.blood:5)
"not always: it is \\"paid"… (len 1631) != ""
first diff at byte 0 (line 1, col 1)

  rerun: blood test 'invoice.it is paid' --engine native
invoice.one is one (depth 0, Direct) native
  fail cases=1: blood failure: assert failed in invoice:invoice.one is one#35 (examples/invoice/invoice_tests.blood:80)
  rerun: blood test 'invoice.one is one' --engine native
invoice.it takes for ever (depth 0, Direct) native
  timeout cases=1: case timed out after 60000 ms
  rerun: blood test 'invoice.it takes for ever' --engine native --timeout='invoice.it takes for ever=120'
listed=0 picked=5 executed=5 passed=1 failed=4 skipped=0 refused=0
"""

WANTED = [
    '\ntest "a thing that never is"\nin none of 5 stories: it flies',
    '\ntest "it is paid"\nnot always: it is paid\n  handler: charge(5)\n  => fails: no',
    '\ntest "one is one"\nblood failure: assert failed in invoice:invoice.one is one#35 (examples/invoice/invoice_tests.blood:80)',
    '\ntest "it takes for ever"\ncase timed out after 60000 ms. Make the input smaller, or check twice, with other bounds at 0',
    "listed=0 picked=5 executed=5 passed=1 failed=4 skipped=0 refused=0",
]

if told(SAID) != WANTED: sys.exit("sdk/service.py tells " + "\n".join(told(SAID)))

# What the tests of another service get to doesn't count here.
SHOP = """query-v2 test scope=reaching
shop.a book is sold (depth 0, Direct) native
  pass cases=1
sdk/explore.blood:148: durable ran: Shop.checkout, Stock.reserve, charge, ask
sdk/serve.blood:80: durable performed: ask
transfer.money moves (depth 0, Direct) native
  pass cases=1
sdk/explore.blood:148: durable ran: Stock.add, refund
sdk/serve.blood:80: durable performed: refund
"""

UNREACHED = [
    "examples/shop: no test gets to refund",
    "examples/shop: no test gets to Stock.add",
    "examples/shop: no test gets to Stock.left",
    "examples/shop: no test looks at what charge asks the server: `charge_action.perform(..)`, with `http.Client.Stub`",
    "examples/shop: no test looks at what refund asks the server: `refund_action.perform(..)`, with `http.Client.Stub`",
]

if sorted(unreached("shop", SHOP)) != sorted(UNREACHED): sys.exit("sdk/service.py tells " + "\n".join(unreached("shop", SHOP)))
