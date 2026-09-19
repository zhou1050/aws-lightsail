#!/bin/bash
# NodeKeeper 默认开机脚本：装 v2node，并用 r7 脚本落地伪装与配置。
# {{...}} 变量由 NodeKeeper 在创建/换机时自动填入：PANEL_URL、SERVER_TOKEN、NODE_ID、INSTANCE_NAME、REGION 是内置的，
# 其余是你自定义的；{{NAME|默认值}} 表示没定义时用默认值。
API_HOST={{PANEL_URL}}
API_KEY={{SERVER_TOKEN}}
NODE_ID={{NODE_ID}}

# ===== 下面四个是自定义变量，在「开机脚本模板」页设置，升级 r7 只改那里 =====
# R7_URL / R7_SHA256：r7 脚本的托管地址和 sha256（对文件执行 sha256sum 得到）
R7_URL={{R7_URL}}
R7_SHA256={{R7_SHA256}}
# 留空 = 按面板里该节点的配置自动判断；某台实例要强行指定时，在该实例的变量里设置
# 档位：1=REALITY+XHTTP auto  2=REALITY+XHTTP packet-up  3=REALITY+TCP+Vision  4=XHTTP+TLS+Nginx
FORCE_PROFILE={{FORCE_PROFILE|}}
FORCE_DOMAIN={{FORCE_DOMAIN|}}
# ================================================================================

LOG=/var/log/nodekeeper-boot.log
exec >>"$LOG" 2>&1
log() { echo "[$(date -Is)] $*"; }
fail() { log "失败: $*"; exit 1; }
export DEBIAN_FRONTEND=noninteractive

log "开始：node=$NODE_ID"
apt-get update -qq && apt-get install -y -qq curl wget jq openssl dnsutils iproute2 ca-certificates \
  || fail "安装依赖失败"

# 向面板查询本节点配置（与 r7 使用同一接口），据此判断档位和域名
CFG=""
for i in 1 2 3 4 5 6; do
  CFG=$(curl -fsS --max-time 20 --get --data-urlencode node_type=v2node \
    --data-urlencode node_id="$NODE_ID" --data-urlencode token="$API_KEY" \
    "${API_HOST%/}/api/v2/server/config") && jq -e 'type=="object" and (.protocol? != null)' <<<"$CFG" >/dev/null 2>&1 && break
  CFG=""; sleep 10
done
[ -n "$CFG" ] || fail "读取面板节点配置失败（面板地址、Server Token、节点 ID 是否正确？）"

PROTOCOL=$(jq -r '(.protocol // "") | ascii_downcase' <<<"$CFG")
TLS=$(jq -r '(.tls // 0) | tostring' <<<"$CFG")
NET=$(jq -r '(.network // "") | ascii_downcase' <<<"$CFG")
FLOW=$(jq -r '(.flow // "") | tostring | ascii_downcase' <<<"$CFG")
MODE=$(jq -r '(.network_settings | if type == "string" then (fromjson? // {}) else (. // {}) end) | (.mode // "auto") | tostring | ascii_downcase' <<<"$CFG")
SNI=$(jq -r '(.tls_settings.server_name // "") | ascii_downcase' <<<"$CFG")

PROFILE="$FORCE_PROFILE"
if [ -z "$PROFILE" ] && [ "$PROTOCOL" = vless ]; then
  case "$TLS:$NET:$MODE" in
    2:xhttp:auto | 2:splithttp:auto) PROFILE=1 ;;
    2:xhttp:packet-up | 2:splithttp:packet-up) PROFILE=2 ;;
    1:xhttp:packet-up | 1:splithttp:packet-up) PROFILE=4 ;;
    2:tcp:*) [ "$FLOW" = xtls-rprx-vision ] && PROFILE=3 ;;
  esac
fi
DOMAIN="${FORCE_DOMAIN:-$SNI}"
log "面板配置：protocol=$PROTOCOL tls=$TLS network=$NET mode=$MODE sni=$SNI -> 档位=${PROFILE:-无} 域名=$DOMAIN"

# 档位 4 需要签证书：先等域名解析到本机（HTTP-01 还要求 80 端口空闲）
if [ "$PROFILE" = 4 ]; then
  for i in $(seq 1 120); do
    MY_IP=$(curl -fsS --max-time 3 http://169.254.169.254/latest/meta-data/public-ipv4 2>/dev/null)
    [ -n "$MY_IP" ] && dig +short A "$DOMAIN" | sed 's/\.$//' | grep -Fxq "$MY_IP" && break
    sleep 5
  done
  dig +short A "$DOMAIN" | sed 's/\.$//' | grep -Fxq "$MY_IP" \
    || log "警告：$DOMAIN 仍未解析到 ${MY_IP:-本机}，证书可能签发失败"
fi

# 安装 v2node（NodeID 写进 /etc/v2node/config.json，r7 靠它识别节点）
if [ ! -r /etc/v2node/config.json ]; then
  wget -q --timeout=30 --tries=3 https://raw.githubusercontent.com/wyx2685/v2node/master/script/install.sh -O /root/v2node-install.sh \
    || fail "下载 v2node 安装脚本失败"
  bash /root/v2node-install.sh --api-host "$API_HOST" --node-id "$NODE_ID" --api-key "$API_KEY" \
    || fail "v2node 安装失败"
fi
systemctl enable v2node >/dev/null 2>&1; systemctl start v2node >/dev/null 2>&1

if [ -z "$PROFILE" ]; then
  log "该节点（$PROTOCOL / tls=$TLS / $NET / $MODE）不属于 r7 的四种档位，只安装了 v2node，未运行 r7"
  exit 0
fi
[ -n "$DOMAIN" ] || fail "面板节点没有 server_name，无法确定域名"

# 档位 4：r7 遇到证书没签出来会直接退出，所以这里先等（最长约 15 分钟）
if [ "$PROFILE" = 4 ]; then
  for i in $(seq 1 180); do
    openssl x509 -in "/etc/v2node/vless${NODE_ID}.cer" -noout -checkend 0 -checkhost "$DOMAIN" >/dev/null 2>&1 \
      && [ -s "/etc/v2node/vless${NODE_ID}.key" ] && break
    sleep 5
  done
fi

# 下载 r7 并校验哈希，再用管道喂两个交互输入（部署模式、域名）
curl -fsSL --max-time 60 "$R7_URL" -o /root/r7.sh || fail "下载 r7 失败（R7_URL 变量是否已设置为真实地址？）"
echo "$R7_SHA256  /root/r7.sh" | sha256sum -c - || fail "r7 哈希不匹配，已拒绝执行"
printf '%s\n%s\n' "$PROFILE" "$DOMAIN" | bash /root/r7.sh || fail "r7 执行失败，见上方输出"
log "完成"
