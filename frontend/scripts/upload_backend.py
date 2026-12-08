"""Serve the unchanged backend on the uploaded logs.

Started by the frontend server (lib/logpulse/upload-engine.ts) with LOGPULSE_DATA_DIR set to the upload
folder. It holds the other end of stdin, so this process stops when the frontend does, however it stops.
"""
import os
import sys
import threading

import uvicorn


def main() -> None:
    server = uvicorn.Server(uvicorn.Config("app.main:app", host="127.0.0.1", port=int(sys.argv[1]),
                                           log_level="warning", timeout_graceful_shutdown=5))

    def stop_with_parent() -> None:
        while os.read(0, 1024):
            pass
        server.should_exit = True

    threading.Thread(target=stop_with_parent, daemon=True).start()
    server.run()


if __name__ == "__main__":
    main()
