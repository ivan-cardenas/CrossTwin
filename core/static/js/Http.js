/**
 * Shared reading of the map endpoints' answers (loaded right after Config.js).
 *
 * The JSON endpoints answer errors as RFC 9457 problem details
 * (application/problem+json: type, title, status, detail; core/http.py::problem),
 * which also repeats `detail` as `error`. These helpers read `detail`, then the
 * legacy `error`, then `title`, so older and newer answers both work.
 */
(function () {
  /** The human-readable message of a parsed error body (or null) and its HTTP status. */
  function message(body, status) {
    return (body && (body.detail || body.error || body.title)) || `HTTP ${status}`;
  }

  /** Parsed JSON of a response; throws Error(message) when it is not ok. */
  async function readJson(response) {
    let data = {};
    try { data = await response.json(); } catch (e) { /* non-JSON error page */ }
    if (!response.ok) throw new Error(message(data, response.status));
    return data;
  }

  /** The message of an error response whose body was already read as text (JSON or plain). */
  function messageFromText(text, status) {
    try {
      return message(JSON.parse(text), status);
    } catch (e) {
      return text || `Error ${status}`;
    }
  }

  window.CrossTwinHttp = { message, readJson, messageFromText };
})();
