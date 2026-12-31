/*
 * =============================================================================
 *  Zabbix 7.0 — Webhook media type "Hydra" (Hydra AIOps)
 * =============================================================================
 *  Sends Zabbix problems, updates and recoveries to Hydra's alert intake
 *  (https://portal.<domain>/alerts/zabbix): one HTTPS request per message; changes nothing.
 *    - the API key is NEVER written to the Zabbix log (not even at debug level)
 *    - clear error messages
 *    - problem UPDATES (acknowledge, comment, close, suppress) never look like a new
 *      problem, so they do not start another AI analysis; the original Zabbix action is
 *      kept in "hydraAction"
 *    - lastReceived is the send time in UTC (Zabbix {DATE} {TIME} is server local time)
 *    - the original level name (Warning, Average, …) is sent as "zabbixSeverity"
 *
 *  Setup: import the ready media type from the portal (Settings → Zabbix → Hydra alerts).
 *  Media type parameters (Alerts → Media types):
 *
 *    hydraUrl       https://portal.<HYDRA_DOMAIN>/alerts/zabbix
 *    hydraKey       <contents of secrets/zabbix_webhook_key>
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
 *    HTTPProxy      (leave empty)
 * =============================================================================
 */
try {
  var params = JSON.parse(value),
    req = new HttpRequest(),
    resp = "";

  var hydraUrl = (typeof params.hydraUrl === "string") ? params.hydraUrl.trim() : "";
  if (hydraUrl === "" || hydraUrl.charAt(0) === "{") {
    throw 'parameter "hydraUrl" is empty (expected https://portal.<domain>/alerts/zabbix)';
  }
  var hydraKey = (typeof params.hydraKey === "string") ? params.hydraKey.trim() : "";
  if (hydraKey === "") {
    throw 'parameter "hydraKey" is empty (contents of secrets/zabbix_webhook_key)';
  }
  if (typeof params.HTTPProxy === "string" && params.HTTPProxy.trim() !== "") {
    req.setProxy(params.HTTPProxy.trim());
  }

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
    // An update of an open problem: state "suppressed" or "acknowledged" (= still open,
    // no new AI analysis). Hydra reads the real ack state from event_ack.
    var supp = action.indexOf("unsuppressed") === -1 && action.indexOf("suppressed") !== -1;
    params.status = supp ? "suppressed" : "acknowledged";
    params.update_action = supp ? "suppressed" : "acknowledged";
  }

  var d = new Date(), p2 = function (n) { return (n < 10 ? "0" : "") + n; };
  params.lastReceived = d.getUTCFullYear() + "." + p2(d.getUTCMonth() + 1) + "." + p2(d.getUTCDate()) +
    " " + p2(d.getUTCHours()) + ":" + p2(d.getUTCMinutes()) + ":" + p2(d.getUTCSeconds());

  // Technical parameters are not sent
  delete params.hydraUrl;
  delete params.hydraKey;
  delete params.HTTPProxy;

  req.addHeader("Accept: application/json");
  req.addHeader("Content-Type: application/json");
  req.addHeader("X-API-KEY: " + hydraKey);

  Zabbix.log(4, "[Hydra Webhook] Sending event " + params.id + " to " + hydraUrl);
  resp = req.post(hydraUrl, JSON.stringify(params));
  var status = req.getStatus();
  Zabbix.log(4, "[Hydra Webhook] Response: HTTP " + status);

  // hydra-intake answers 202 (stored) or 200 (a test message)
  if (status !== 202 && status !== 200) {
    throw "Hydra returned HTTP " + status + ": " + resp;
  }
  return "OK";
} catch (error) {
  Zabbix.log(3, "[Hydra Webhook] Sending failed: " + error);
  throw "Hydra webhook error: " + error;
}
