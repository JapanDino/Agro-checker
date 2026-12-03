"""HTTP server used by the two local agronomy applications."""
from http.server import ThreadingHTTPServer


class LocalHTTPServer(ThreadingHTTPServer):
    # Two browser sessions can load the application and prime the offline cache at once.
    request_queue_size = 128
