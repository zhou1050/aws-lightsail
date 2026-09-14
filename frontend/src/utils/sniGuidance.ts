export const sniGuidance = [
  '必须：国外网站、支持 TLSv1.3 与 HTTP/2，且域名本身不是跳转站。',
  '加分：IP 地理位置靠近服务器、ServerHello 后的消息能够一并加密、有 OCSP stapling、本身屏蔽中国大陆直连，并允许 TCP/80 与 UDP/443 转发。',
  '避免：已被墙的域名、与自己业务相关的域名，以及同一台机器的多个节点共用同一个 dest。',
]
