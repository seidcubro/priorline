-- Counting visits to the site, without anything that names a visitor.
--
-- The site counted nothing until now. These two tables are the whole of what
-- it keeps: one row a page view, and one salt a week.
--
-- `visitor` is a short code made on the server from the IP address, the
-- browser description and that week's salt. The address and the description
-- are never written here. The salt is deleted when its week ends, after which
-- the codes of that week cannot be tied to a person, to an address, or to the
-- codes of any other week. So the table can say how many people came and how
-- many came back within a week, and nothing more than that about any of them.
--
-- `session` is a random string the page makes when it loads and forgets when
-- it closes. It is not kept in the browser.
--
-- `source` is the referring site reduced to one word (instagram, google,
-- direct) and `campaign` is the tag on the link when there was one. A visit
-- with a tag is the only kind that can be credited to a post for certain.
--
-- `event` is for named things that happen on a page. There are none yet. It is
-- here so that a sign-up, when there is one, lands in the same table with the
-- same source beside it.

CREATE TABLE IF NOT EXISTS site_visits (
  id        BIGSERIAL PRIMARY KEY,
  at        TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  day       DATE NOT NULL,
  week      TEXT NOT NULL,
  visitor   TEXT NOT NULL,
  session   TEXT NOT NULL,
  path      TEXT NOT NULL,
  landing   BOOLEAN NOT NULL DEFAULT FALSE,
  source    TEXT,
  campaign  TEXT,
  medium    TEXT,
  seconds   INTEGER,
  narrow    BOOLEAN,
  event     TEXT
);

CREATE INDEX IF NOT EXISTS idx_site_visits_day ON site_visits (day);
CREATE INDEX IF NOT EXISTS idx_site_visits_session ON site_visits (session, path);

CREATE TABLE IF NOT EXISTS site_visit_salts (
  week  TEXT PRIMARY KEY,
  salt  TEXT NOT NULL
);
