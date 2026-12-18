CREATE TABLE tokens (
  id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  name text NOT NULL UNIQUE,
  role text NOT NULL CHECK(role IN ('worker','client')),
  token_hash bytea NOT NULL UNIQUE,
  created timestamptz NOT NULL DEFAULT now(),
  revoked timestamptz
);
-- Воркер помнит, каким токеном он зарегистрирован: один идентификатор
-- принадлежит одному токену, а один токен обслуживает много воркеров.
ALTER TABLE workers ADD COLUMN token_id bigint REFERENCES tokens(id);
