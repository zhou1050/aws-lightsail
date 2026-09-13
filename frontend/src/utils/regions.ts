const REGION_NAMES_ZH: Record<string, string> = {
  'us-east-1': '美国东部（弗吉尼亚北部）',
  'us-east-2': '美国东部（俄亥俄）',
  'us-west-2': '美国西部（俄勒冈）',
  'ap-east-1': '亚太（香港）',
  'ap-southeast-3': '亚太（雅加达）',
  'ap-southeast-5': '亚太（马来西亚）',
  'ap-south-1': '亚太（孟买）',
  'ap-northeast-2': '亚太（首尔）',
  'ap-southeast-1': '亚太（新加坡）',
  'ap-southeast-2': '亚太（悉尼）',
  'ap-northeast-1': '亚太（东京）',
  'ca-central-1': '加拿大（中部）',
  'eu-central-1': '欧洲（法兰克福）',
  'eu-west-1': '欧洲（爱尔兰）',
  'eu-west-2': '欧洲（伦敦）',
  'eu-west-3': '欧洲（巴黎）',
  'eu-north-1': '欧洲（斯德哥尔摩）',
  'eu-south-2': '欧洲（西班牙）',
  'sa-east-1': '南美洲（圣保罗）',
}

const OPT_IN_REGIONS = new Set([
  'ap-east-1',
  'ap-southeast-3',
  'ap-southeast-5',
  'eu-south-2',
])

export function regionNameZh(region: string): string {
  return REGION_NAMES_ZH[region] || region
}

export function formatRegion(region: string): string {
  const name = regionNameZh(region)
  return name === region ? region : `${name} · ${region}`
}

export function formatRegionOption(region: string, fallbackName?: string): string {
  const name = REGION_NAMES_ZH[region] || fallbackName || region
  const optIn = OPT_IN_REGIONS.has(region) ? ' · 需在 AWS 启用' : ''
  return name === region ? region : `${name} · ${region}${optIn}`
}
