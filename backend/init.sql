\getenv app_password DB_PASSWORD
CREATE ROLE latena LOGIN NOSUPERUSER CREATEDB PASSWORD :'app_password';
CREATE DATABASE latena_a1 OWNER latena;
