# =============================================================================
#  Homer — početna strana Hydra AIOps portala
# =============================================================================
#  ŠABLON: install.sh zamenjuje __HYDRA_DOMAIN__, __ZABBIX_WEB_URL__ i
#  __NETBOX_WEB_URL__ (lokalni ili spoljni NetBox) i
#  upisuje gotov fajl u runtime/homer/config.yml.
#  Ikonice su emoji (rade bez interneta — bez spoljnih fontova/CDN-a).
# =============================================================================
title: "Hydra AIOps"
subtitle: "Centralni portal za L2/L3 tim"
header: true
footer: '<p>Hydra AIOps — samo read-only AI dijagnostika. Izmene na infrastrukturi radi isključivo inženjer.</p>'

columns: "3"
# Isključeno: portal je iza Authelia SSO-a, pa bi provera davala lažna upozorenja
connectivityCheck: false

defaults:
  layout: columns
  colorTheme: auto

message:
  style: "is-info"
  title: "Kako radi"
  content: >-
    Zabbix alarm → Keep (spajanje duplikata) → HolmesGPT (AI istraga, samo čitanje)
    → email L2/L3 timu i arhiva u ClickHouse → izveštaji u Superset-u.

services:
  - name: "🚨 Alarmi i incidenti"
    items:
      - name: "Keep"
        subtitle: "Alarmi, incidenti, workflow-i, AI trijaža"
        tag: "alarmi"
        url: "https://keep.__HYDRA_DOMAIN__"
        target: "_blank"
      - name: "Zabbix"
        subtitle: "Monitoring mreže, servera i Kubernetes-a"
        tag: "monitoring"
        url: "__ZABBIX_WEB_URL__"
        target: "_blank"

  - name: "🗺️ Topologija"
    items:
      - name: "NetBox"
        subtitle: "Portovi, kablovi, VLAN-ovi, IP adrese, rekovi"
        tag: "source of truth"
        url: "__NETBOX_WEB_URL__"
        target: "_blank"

  - name: "📊 Analitika"
    items:
      - name: "Superset"
        subtitle: "Trendovi kvarova, MTTR, arhiva AI izveštaja"
        tag: "BI"
        url: "https://superset.__HYDRA_DOMAIN__"
        target: "_blank"
      - name: "Odjava"
        subtitle: "Završi sesiju (Authelia)"
        tag: "SSO"
        url: "https://auth.__HYDRA_DOMAIN__/logout"
