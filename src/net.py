"""One HTTP function, replaced by a fake in tests."""
import urllib.error
import urllib.request

class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):  # never forward a token to another host
        return None

OPENER = urllib.request.build_opener(NoRedirect)

def transport(method, url, headers, body, timeout):
    request = urllib.request.Request(url, data=body, headers={"User-Agent": "jobsearch/1.0", **headers}, method=method)
    try:
        with OPENER.open(request, timeout=timeout) as response:
            return response.status, {k.lower(): v for k, v in response.headers.items()}, response.read()
    except urllib.error.HTTPError as e:
        return e.code, {k.lower(): v for k, v in e.headers.items()}, e.read()
    except urllib.error.URLError as e:
        raise ConnectionError(str(e.reason)) from e
