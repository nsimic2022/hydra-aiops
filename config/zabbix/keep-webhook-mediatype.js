/*
 * =============================================================================
 *  Zabbix 7.0 — Webhook media type "Hydra Keep" (Hydra AIOps)
 * =============================================================================
 *  Šalje Zabbix probleme i oporavke u Keep (https://keep-api.<domen>/alerts/event/zabbix).
 *  Zasnovano na zvaničnom Keep Zabbix skriptu (MIT licenca), uz izmene:
 *    - API ključ se NE upisuje u Zabbix log (ni na debug nivou)
 *    - jasne poruke o grešci
 *
 *  Podešavanje: README.md → "Povezivanje Zabbix-a sa Keep-om".
 *  Parametri media type-a (Administration → Media types → Create → Webhook):
 *
 *    keepApiUrl     https://keep-api.<HYDRA_DOMAIN>/alerts/event/zabbix
 *    keepApiKey     <sadržaj secrets/keep_zabbix_api_key>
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
 *    HTTPProxy      (ostaviti prazno)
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
    throw 'parametar "keepApiUrl" je prazan (očekuje se https://keep-api.<domen>/alerts/event/zabbix)';
  }

  var keepApiKey = params.keepApiKey;
  if (!keepApiKey || (typeof keepApiKey === "string" && keepApiKey.trim() === "")) {
    throw 'parametar "keepApiKey" je prazan (sadržaj secrets/keep_zabbix_api_key)';
  }

  // Keep spaja Zabbix nivoe Warning i Average u jedan (WARNING) i ne čuva original.
  // Zato originalni naziv nivoa šaljemo i kao posebno polje (Hydra ga arhivira).
  if (typeof params.severity === "string") {
    params.zabbixSeverity = params.severity;
  }

  // Ne šaljemo tehničke parametre u Keep
  delete params.keepApiUrl;
  delete params.keepApiKey;
  delete params.HTTPProxy;

  req.addHeader("Accept: application/json");
  req.addHeader("Content-Type: application/json");
  req.addHeader("X-API-KEY: " + keepApiKey);

  Zabbix.log(4, "[Hydra Keep Webhook] Šaljem event " + params.id + " na " + keepApiUrl);

  resp = req.post(keepApiUrl, JSON.stringify(params));
  var status = req.getStatus();

  Zabbix.log(4, "[Hydra Keep Webhook] Odgovor: HTTP " + status);

  // Keep vraća 202 Accepted kada primi alarm
  if (status !== 202 && status !== 200) {
    throw "Keep je vratio HTTP " + status + ": " + resp;
  }
  return "OK";
} catch (error) {
  Zabbix.log(3, "[Hydra Keep Webhook] Slanje nije uspelo: " + error);
  throw "Hydra Keep webhook greška: " + error;
}
