"""A tool server without any library: quick to start, and as awkward as the test wishes.

The only argument is JSON with these wishes, all optional:
  tools     a file with the definitions of its tools, read again for every list
  journal   a file that gets a line for each start, each message and each child
  says      a line for stderr, in which $KEY stands for the variable of that name
  exits     ends right after the start
  mute      never answers
  silent    does not answer what it does not know, instead of refusing it
  child     starts another program that would go on for a minute
  stubborn  does not end when it is asked to
  zero      puts the character zero into every text it sends
"""

import json
import os
import signal
import subprocess
import sys
import time

wish = json.loads(sys.argv[1]) if len(sys.argv) > 1 else {}


def note(line: str) -> None:
    if "journal" in wish:
        with open(wish["journal"], "a") as journal:
            journal.write(line + "\n")


def send(**message) -> None:
    text = json.dumps({"jsonrpc": "2.0", **message})
    print(text.replace("give", "g\\u0000ive") if wish.get("zero") else text, flush=True)


def tools() -> list[dict]:
    if "tools" in wish:
        with open(wish["tools"]) as file:
            return json.load(file)
    return [{"name": "echo", "description": "Will give back what it gets", "inputSchema": {"type": "object"}}]


def call(number, name: str, arguments: dict, _meta: dict | None = None) -> None:
    if name == "die":
        os._exit(1)
    if name in ("wait", "refuse"):  # reports progress once, and then nothing more
        progress = {"progress": 1, "total": 2, "progressToken": _meta["progressToken"], **arguments}
        send(method="notifications/progress", params=progress)
        if name == "refuse":
            send(id=number, error={"code": -32000, "message": "I give up"})
        return
    if name == "change":
        send(method="notifications/tools/list_changed")
    if name == "nonsense":
        return send(id=number, result={"content": "of no known kind"})
    if name == "secret":
        arguments = {"key": os.environ.get("KEY")}
    send(id=number, result={"content": [{"type": "text", "text": json.dumps(arguments)}]})


def answer(message: dict) -> None:
    method, params = message.get("method"), message.get("params") or {}
    note(f"{method} {params.get('name', '')}".strip())
    if method == "initialize":
        result = {"protocolVersion": "2025-06-18", "capabilities": {"tools": {"listChanged": True}}}
        send(id=message["id"], result=result | {"serverInfo": {"name": "plain", "version": "1.2"}})
    elif method == "tools/list":
        send(id=message["id"], result={"tools": tools()})
    elif method == "tools/call":
        call(message["id"], **params)
    elif "id" in message and not wish.get("silent"):
        send(id=message["id"], error={"code": -32601, "message": "Method not found"})


note(f"started {os.getpid()}")
print(os.path.expandvars(wish.get("says", "I am up")), file=sys.stderr, flush=True)
if wish.get("exits"):
    sys.exit(1)
if wish.get("child"):
    nothing = subprocess.DEVNULL
    code = "import time; time.sleep(60)"
    note(f"child {subprocess.Popen([sys.executable, '-c', code], stdin=nothing, stdout=nothing, stderr=nothing).pid}")
if wish.get("stubborn"):
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
for line in sys.stdin:
    if not wish.get("mute"):
        answer(json.loads(line))
while wish.get("stubborn"):
    time.sleep(1)
