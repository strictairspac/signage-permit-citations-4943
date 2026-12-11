from urllib.parse import parse_qs, urlsplit

from app.errors import BusinessError, Missing, PayloadTooLarge
from app.jsoncodec import MAX_BODY, load, object_value


def read_body(handler):
    if handler.headers.get("Transfer-Encoding"):
        raise BusinessError("Chunked request bodies are unsupported")
    lengths = handler.headers.get_all("Content-Length", [])
    if not lengths:
        # Bodyless POST to an action endpoint (e.g. order recheck).
        return {}
    if len(lengths) != 1 or not lengths[0].isascii() or not lengths[0].isdecimal():
        raise BusinessError("Provide a valid Content-Length")
    count = int(lengths[0])
    if count == 0:
        return {}
    if handler.headers.get_content_type() != "application/json":
        raise BusinessError("Content-Type must be application/json")
    if not 0 < count <= MAX_BODY:
        raise PayloadTooLarge("JSON body must contain between 1 byte and 1 MiB")
    raw = handler.rfile.read(count)
    if len(raw) != count:
        raise BusinessError("Request body was incomplete")
    return object_value(load(raw))


def target(path):
    split = urlsplit(path)
    if split.scheme or split.netloc or split.fragment:
        raise BusinessError("Invalid request target")
    try:
        query = parse_qs(split.query, keep_blank_values=True, max_num_fields=8)
    except ValueError as error:
        raise BusinessError("Too many query parameters") from error
    if any(len(values) != 1 for values in query.values()):
        raise BusinessError("Repeated query parameter")
    return split.path, {key: values[0] for key, values in query.items()}


def query_integer(query, field, default=None, optional=False):
    raw = query.get(field)
    if raw is None and (optional or default is not None):
        return default
    if raw is None or not raw.isascii() or not raw.isdecimal() or len(raw) > 10:
        raise BusinessError(f"Invalid {field}")
    return int(raw)


ORDER_ROOTS = ("/v1/orders", "/v1/spare-orders", "/v1/permits")
ORDER_PREFIXES = tuple(root + "/" for root in ORDER_ROOTS)


def dispatch_get(service, actor, path, query):
    if path == "/v1/profile":
        return service.profile()
    if path == "/v1/releases":
        return service.info(actor)
    if path == "/v1/deltas":
        return service.deltas(actor, query_integer(query, "after", 0),
                              query_integer(query, "ceiling", optional=True), query_integer(query, "limit", 25))
    if path == "/v1/audit":
        return {"events": service.events(actor, query_integer(query, "after", 0))}
    if path == "/v1/measurements":
        return service.measurements(actor, query_integer(query, "generation"))
    if path in ORDER_ROOTS:
        return service.list_orders(actor, query_integer(query, "limit", 50))
    for prefix in ORDER_PREFIXES:
        if path.startswith(prefix):
            remainder = path[len(prefix):].strip("/")
            if remainder.endswith("/recheck"):
                order_id = remainder[:-len("/recheck")].strip("/")
                if order_id:
                    return service.recheck_order(actor, order_id)
            if remainder and "/" not in remainder:
                return service.get_order(actor, remainder)
    raise Missing("No such endpoint")


def dispatch_post(service, actor, path, payload, key):
    if path == "/v1/search":
        return service.search(actor, payload.get("query"), payload.get("observe", False))
    if path == "/v1/preview":
        return service.preview(actor, payload)
    if path == "/v1/feedback":
        return service.add_feedback(actor, payload)
    if path in ORDER_ROOTS:
        return service.create_order(actor, payload)
    for prefix in ORDER_PREFIXES:
        if path.startswith(prefix) and path.endswith("/recheck"):
            order_id = path[len(prefix):-len("/recheck")].strip("/")
            if order_id and "/" not in order_id:
                return service.recheck_order(actor, order_id)
    commands = {"ingest", "stage", "publish", "rollback", "operate"}
    prefix = "/v1/"
    if path.startswith(prefix) and path[len(prefix):] in commands:
        return service.edit(actor, path[len(prefix):], payload, key)
    raise Missing("No such endpoint")
