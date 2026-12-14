"""The MySQL schema (what XAMPP runs) and the SQLite mirror (what tests run) must match."""

import os
import re
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SKIP_WORDS = {"PRIMARY", "UNIQUE", "KEY", "CONSTRAINT", "INDEX", "FOREIGN", "CHECK"}


def tables(path):
    with open(path, encoding="utf-8") as handle:
        sql = re.sub(r"--[^\n]*", "", handle.read())
    result = {}
    for match in re.finditer(r"CREATE TABLE(?: IF NOT EXISTS)? (\w+) \((.*?)\)\s*(?:ENGINE[^;]*)?;", sql, re.S):
        columns = set()
        for line in match.group(2).split("\n"):
            word = line.strip().split(" ")[0].strip("`,")
            if word and word.upper() not in SKIP_WORDS and re.fullmatch(r"[a-z_]+", word):
                columns.add(word)
        result[match.group(1)] = columns
    return result


def views(path):
    with open(path, encoding="utf-8") as handle:
        return set(re.findall(r"CREATE (?:OR REPLACE )?VIEW (\w+)", handle.read()))


class SchemaParityTests(unittest.TestCase):
    def test_same_tables_columns_and_views(self):
        mysql_path = os.path.join(ROOT, "database", "rqms_v2.sql")
        sqlite_path = os.path.join(ROOT, "tests", "sqlite_schema.sql")
        mysql_tables, sqlite_tables = tables(mysql_path), tables(sqlite_path)
        self.assertEqual(len(mysql_tables), 15)
        self.assertEqual(set(mysql_tables), set(sqlite_tables))
        for name in mysql_tables:
            self.assertEqual(mysql_tables[name], sqlite_tables[name], name)
        self.assertEqual(views(mysql_path), views(sqlite_path))

    def test_every_foreign_key_column_has_an_index_in_mysql(self):
        with open(os.path.join(ROOT, "database", "rqms_v2.sql"), encoding="utf-8") as handle:
            sql = handle.read()
        for table, body in re.findall(r"CREATE TABLE IF NOT EXISTS (\w+) \((.*?)\) ENGINE", sql, re.S):
            indexed = set(re.findall(r"(?:KEY|PRIMARY KEY)\s*\w*\s*\((\w+)", body))
            for column in re.findall(r"FOREIGN KEY \((\w+)\)", body):
                self.assertIn(column, indexed, "{}.{} needs an index".format(table, column))

    def test_mysql_script_splits_into_statements(self):
        import init_db

        with open(os.path.join(ROOT, "database", "rqms_v2.sql"), encoding="utf-8") as handle:
            statements = init_db.split_sql(handle.read())
        creates = [s for s in statements if s.startswith("CREATE TABLE")]
        self.assertEqual(len(creates), 15)
        self.assertTrue(statements[0].startswith("CREATE DATABASE"))
        self.assertTrue(all(";" not in s for s in statements))


if __name__ == "__main__":
    unittest.main()


class SetupScriptTests(unittest.TestCase):
    def test_demo_data_runs_through_the_real_queue_functions(self):
        import init_db
        from tests.base import RqmsTestCase

        case = RqmsTestCase("run")
        case.setUp()
        try:
            init_db.add_demo_data()
            from rqms import db

            self.assertEqual(db.query_one("SELECT COUNT(*) AS n FROM visits")["n"], 8)
            self.assertEqual(db.query_one("SELECT COUNT(*) AS n FROM exam_results")["n"], 1)
        finally:
            case.tearDown()
