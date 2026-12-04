-- 确保数据库与非超级用户 RLS 执行角色存在
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'ad_saas_app') THEN
        CREATE ROLE ad_saas_app NOLOGIN NOSUPERUSER NOBYPASSRLS;
    END IF;
END
$$;

SELECT 'CREATE DATABASE langfuse'
WHERE NOT EXISTS (SELECT FROM pg_database WHERE datname = 'langfuse')\gexec
