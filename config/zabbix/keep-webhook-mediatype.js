/*
 * =============================================================================
 *  Zabbix 7.0 — Webhook media type "Hydra Keep" (Hydra AIOps)
 * =============================================================================
 *  Sends Zabbix problems and recoveries to Keep (https://keep-api.<domain>/alerts/event/zabbix)
 *  and the same message straight to Hydra (https://portal.<domain>/webhook/zabbix), so the
 *  problem is in INCIDENTS within seconds even while Keep is busy (parameter hydraUrl;
 *  empty = Keep only, as before).
 *  Based on the official Keep Zabbix script (MIT license), with changes:
 *    - the API key is NEVER written to the Zabbix log (not even at debug level)
 *    - clear error messages
 *    - problem UPDATES (acknowledge, comment, close, suppress) never look like a new
 *      problem to Keep, so they do not start another AI analysis; the original Zabbix
 *      action is kept in "hydraAction" (Keep 0.55 treats "unsuppressed" as suppressed)
 *    - lastReceived is the send time in UTC (Zabbix {DATE} {TIME} is server local time)
 *
 *  Setup: import the ready media type from the portal (Settings → Zabbix → Hydra alerts).
 *  Media type parameters (Alerts → Media types):
 *
 *    keepApiUrl     https://keep-api.<HYDRA_DOMAIN>/alerts/event/zabbix
 *    keepApiKey     <contents of secrets/keep_zabbix_api_key>
 *    id             {EVENT.ID}
 *    triggerId      {TRIGGER.ID}
 *    lastReceived   {DATE} {TIME}
 *    message        {ALERT.MESSAGE}
 *    name           {EVENT.NAME}
 *    service        {HOST.HOST}
 *    severity       {EVENT.SEVERITY}
 *    status         {EVENT.STATUS}
 *    tags           {EVENT.TAGSJSON}
 *    description    {TRIGGER.DESCRIPTION}
 *    time           {EVENT.TIME}
 *    value          {EVENT.VALUE}
 *    hostIp         {HOST.IP}
 *    hostName       {HOST.NAME}
 *    url            {$ZABBIX.URL}
 *    update_action  {EVENT.UPDATE.ACTION}
 *    event_ack      {EVENT.ACK.STATUS}
 *    ackUser        {USER.FULLNAME}      (who acknowledged / closed / suppressed; updates only)
 *    hydraUrl       https://portal.<HYDRA_DOMAIN>/webhook/zabbix   (optional; the same key)
 *    HTTPProxy      (leave empty)
 * =============================================================================
 */
try {
  var params = JSON.parse(value),
    req = new HttpRequest(),
    resp = "";

  if (typeof params.HTTPProxy === "string" && params.HTTPProxy.trim() !== "") {
    req.setProxy(params.HTTPProxy);
  }

  var keepApiUrl = params.keepApiUrl;
  if (!keepApiUrl || (typeof keepApiUrl === "string" && keepApiUrl.trim() === "")) {
    throw 'parameter "keepApiUrl" is empty (expected https://keep-api.<domain>/alerts/event/zabbix)';
  }

  var keepApiKey = params.keepApiKey;
  if (!keepApiKey || (typeof keepApiKey === "string" && keepApiKey.trim() === "")) {
    throw 'parameter "keepApiKey" is empty (contents of secrets/keep_zabbix_api_key)';
  }

  // Keep merges the Zabbix levels Warning and Average into one (WARNING) and does not keep the original.
  // That is why the original level name is also sent as a separate field (Hydra archives it).
  if (typeof params.severity === "string") {
    params.zabbixSeverity = params.severity;
  }

  // Unresolved macros stay as "{...}" (e.g. in a problem message or the Test button)
  var macro = function (v) { return typeof v !== "string" || v === "" || v.charAt(0) === "{"; };
  var action = macro(params.update_action) ? "" : params.update_action.toLowerCase();
  params.hydraAction = action;
  if (macro(params.ackUser)) {
    params.ackUser = "";
  }
  if (action !== "" && String(params.status).toUpperCase() !== "RESOLVED") {
    // An update of an open problem: Keep state "suppressed" or "acknowledged" (= still open,
    // no new AI analysis). Hydra reads the real ack state from event_ack.
    var supp = action.indexOf("unsuppressed") === -1 && action.indexOf("suppressed") !== -1;
    params.status = supp ? "suppressed" : "acknowledged";
    params.update_action = supp ? "suppressed" : "acknowledged";
  }

  var d = new Date(), p2 = function (n) { return (n < 10 ? "0" : "") + n; };
  params.lastReceived = d.getUTCFullYear() + "." + p2(d.getUTCMonth() + 1) + "." + p2(d.getUTCDate()) +
    " " + p2(d.getUTCHours()) + ":" + p2(d.getUTCMinutes()) + ":" + p2(d.getUTCSeconds());

  // Technical parameters are not sent to Keep
  var hydraUrl = (typeof params.hydraUrl === "string") ? params.hydraUrl.trim() : "";
  var proxy = (typeof params.HTTPProxy === "string") ? params.HTTPProxy.trim() : "";
  delete params.keepApiUrl;
  delete params.keepApiKey;
  delete params.HTTPProxy;
  delete params.hydraUrl;

  // 1) Straight into Hydra's INCIDENTS (fast path). A failure here is only logged: Keep below still
  //    gets the message, and Hydra's sync finds anything that was missed within a minute.
  if (hydraUrl !== "" && hydraUrl.charAt(0) !== "{") {
    try {
      var hreq = new HttpRequest();
      if (proxy !== "") {
        hreq.setProxy(proxy);
      }
      hreq.addHeader("Content-Type: application/json");
      hreq.addHeader("X-API-KEY: " + keepApiKey);
      hreq.post(hydraUrl, JSON.stringify(params));
      Zabbix.log(4, "[Hydra Keep Webhook] Hydra: HTTP " + hreq.getStatus());
      if (hreq.getStatus() !== 200) {
        Zabbix.log(3, "[Hydra Keep Webhook] Hydra did not take event " + params.id + ": HTTP " + hreq.getStatus());
      }
    } catch (herr) {
      Zabbix.log(3, "[Hydra Keep Webhook] Hydra not reachable for event " + params.id + ": " + herr);
    }
  }

  req.addHeader("Accept: application/json");
  req.addHeader("Content-Type: application/json");
  req.addHeader("X-API-KEY: " + keepApiKey);

  Zabbix.log(4, "[Hydra Keep Webhook] Sending event " + params.id + " to " + keepApiUrl);

  resp = req.post(keepApiUrl, JSON.stringify(params));
  var status = req.getStatus();

  Zabbix.log(4, "[Hydra Keep Webhook] Response: HTTP " + status);

  // Keep returns 202 Accepted when it receives the alert
  if (status !== 202 && status !== 200) {
    throw "Keep returned HTTP " + status + ": " + resp;
  }
  return "OK";
} catch (error) {
  Zabbix.log(3, "[Hydra Keep Webhook] Sending failed: " + error);
  throw "Hydra Keep webhook error: " + error;
}
