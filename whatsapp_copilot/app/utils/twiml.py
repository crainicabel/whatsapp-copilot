from fastapi import Response

EMPTY_TWIML = '<?xml version="1.0" encoding="UTF-8"?><Response></Response>'


def twiml_response(content: str = EMPTY_TWIML) -> Response:
    return Response(
        content=content,
        media_type="application/xml",
        status_code=200,
    )


def twiml_message(body: str) -> str:
    safe = body.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        f"<Response><Message>{safe}</Message></Response>"
    )
