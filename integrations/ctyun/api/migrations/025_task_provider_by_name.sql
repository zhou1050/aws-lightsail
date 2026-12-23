-- 024 补不出云厂商的旧任务（服务器后来被删了，多是重装系统）：看服务器名开头（「华为云-北京四」「火山引擎-上海」）
UPDATE task_targets SET provider = CASE
    WHEN server_name LIKE '华为云%' THEN 'huawei'
    WHEN server_name LIKE '火山引擎%' THEN 'volcengine'
    WHEN server_name LIKE '天翼云%' THEN 'ctyun'
    WHEN server_name LIKE '腾讯云%' THEN 'tencent'
    ELSE '' END
WHERE provider = '';
