import os

from app import create_app

app = create_app()

if __name__ == "__main__":
    # With the reloader, only the child process serves requests, so only it should run the worker.
    if os.environ.get("WERKZEUG_RUN_MAIN") == "true":
        from app.services import notify
        notify.start_worker(app)
    app.run(debug=True)