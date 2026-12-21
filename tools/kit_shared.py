"""Two separate clients, real Swift launch/exit, a single leased engine and budget."""
import argparse
import fcntl
import json
import os
from pathlib import Path
import select
import socket
import subprocess
import tempfile
import time

from kit_smoke import attach, prompt, ROOT


def command(owner, text=None):
    if text:
        owner.stdin.write((text + "\n").encode())
        owner.stdin.flush()
    assert select.select([owner.stdout], [], [], 90)[0], "host timeout"
    response = owner.stdout.readline().decode().strip()
    assert response, f"Swift host closed ({owner.poll()})"
    return response


def reclaimed(folder, timeout=12):
    fd = os.open(folder, os.O_RDONLY | os.O_DIRECTORY)
    try:
        until = time.monotonic() + timeout
        while True:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                return True
            except BlockingIOError:
                if time.monotonic() >= until:
                    return False
                time.sleep(.05)
    finally:
        os.close(fd)


def close(sock):
    try:
        sock.shutdown(socket.SHUT_RDWR)
    except OSError:
        pass
    sock.close()


def check(engine, path, case):
    shared = case != "private"
    process = subprocess.Popen([ROOT/".build/kit-lease-check", engine, path, "shared" if shared else "private"],
                               stdin=subprocess.PIPE, stdout=subprocess.PIPE)
    sockets = []
    result = dict(case=case)

    def connect(name, scope, ttl=90):
        invite = json.loads(command(process, f"grant {name} {scope} {ttl}"))
        sock, client = attach(invite)
        sockets.append(sock)
        info = client.wait(None, "ready")[1]
        assert info["shared"] == shared and info["state"]["cap"] == 2150*1024**2
        return client, Path(invite["path"])

    try:
        assert command(process) == "ready"
        if case == "graceful":
            result["model"] = command(process, "warm")
        observer, endpoint = connect("observer", "observe")
        if case == "observer":
            command(process, "grant unused chat 90")  # an unclaimed ticket cannot pin the process
        else:
            other, _ = connect("other", "chat,observe", 2 if case == "expire" else 90)
        if case == "graceful":
            victim, _ = connect("victim", "chat")
            victim.send("secret", "chat", args=prompt("Count up to 500, one number per line.", 480))
            victim.wait("secret", "delta")
            assert not other.call("alien", "cancel", target="secret")["accepted"]
            assert other.call("tasks", "tasks")["tasks"] == []
            assert command(process, "revoke victim") == "revoked"
            victim.wait(None, "EOF")
            other.send("answer", "chat", args=prompt("Write the full list of all integers from 1 to 300 in numerical order. Write each on a separate line.", 480))
            other.wait("answer", "delta")
            assert [t["id"] for t in other.call("jobs", "tasks")["tasks"]] == ["answer"]
        if case == "crash":
            other.send("answer", "chat", args=prompt("Say hello to a friend in English.", 64))
            other.wait("answer", "started")
            process.kill()  # solely our test child, never the user's application
        else:
            process.stdin.write(b"close\n")
            process.stdin.flush()
        code = process.wait(timeout=8)
        assert code == (-9 if case == "crash" else 0), code
        exited = time.monotonic()
        if case in ("graceful", "crash"):
            stamp, packet = other.wait("answer")
            assert stamp > exited and packet["text"] == "".join(p["text"] for p in other.packets("answer", "delta"))
            if case == "graceful":
                assert packet["cold"] is False
            assert not reclaimed(path, 0)
            status = other.call("active", "status")["state"]
            assert {c["name"] for c in status["clients"]} == {"other", "observer"}
            assert status["workers"] == 1 and status["warm"] == packet["model"]
            again = other.call("after", "chat", args=prompt("请用一句话说早上好。", 48))
            assert again["text"] and not again["cold"]
            result.update(continuedMs=round((stamp-exited)*1000), workers=status["workers"],
                          warmAfterExit=not again["cold"], workerMiB=round(status["footprint"]/1024**2, 1),
                          capMiB=status["cap"]//1024**2, tokens=packet["tokens"])
            close(sockets[1])
        elif case in ("private", "expire"):
            other.wait(None, "EOF", timeout=6)
        observer.wait(None, "EOF", timeout=8)
        assert reclaimed(path) and not endpoint.exists()
        result.update(reclaimed=True)
        print("PASS", result, flush=True)
        return result
    finally:
        for s in sockets:
            close(s)
        process.stdin.close()
        if process.poll() is None:
            process.wait(timeout=10)
        process.stdout.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--engine", type=Path, default=ROOT/"dist/MicaRunKit/engine")
    parser.add_argument("--output", type=Path)
    opts = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="MicaRun leases ") as tmp:
        results = [check(opts.engine.resolve(), Path(tmp)/case, case)
                   for case in ("graceful", "crash", "private", "observer", "expire")]
    if opts.output:
        opts.output.write_text(json.dumps(results, indent=2) + "\n")
