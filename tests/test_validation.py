import unittest

from mini_cluster import config
from mini_cluster.validation import (
    canonical_json,
    json_size,
    parse_job_request,
    parse_request_json,
    truncate_detail,
    validate_json_object,
)


class ValidationTests(unittest.TestCase):
    def test_canonical_json_is_stable_and_utf8(self) -> None:
        value = {'b': 'привет', 'a': [1, {'z': 2, 'y': True}]}
        text = canonical_json(value)
        self.assertEqual(text, '{"a":[1,{"y":true,"z":2}],"b":"привет"}')
        self.assertEqual(json_size(value), len(text.encode('utf-8')))

    def test_validate_json_object_accepts_nested_objects(self) -> None:
        value = {'a': 1, 'b': ['x', {'c': 0.5}], 'd': None, 'e': False}
        self.assertIs(validate_json_object(value, 10_000), value)

    def test_validate_json_object_rejects_non_objects_and_bad_values(self) -> None:
        bad: list[object] = [
            [],
            'text',
            1,
            {'a': float('nan')},
            {'a': float('inf')},
            {'a': -0.0},
            {'a': 1e16},
            {'a': 1e-7},
            {'a': {'b': '\x00'}},
            {'a': '\x00'},
            {'\x00': 1},
        ]
        for value in bad:
            with self.subTest(value=value), self.assertRaises(ValueError):
                validate_json_object(value, 10_000)

    def test_validate_json_object_checks_size_and_depth(self) -> None:
        with self.assertRaises(ValueError):
            validate_json_object({'a': '12345'}, 5)
        ok: object = {}
        for _ in range(config.MAX_JSON_DEPTH - 1):
            ok = {'x': ok}
        validate_json_object(ok, 10_000)
        too_deep = {'x': ok}
        with self.assertRaises(ValueError):
            validate_json_object(too_deep, 10_000)

    def test_parse_request_json_rejects_duplicates_constants_and_utf8(self) -> None:
        self.assertEqual(parse_request_json(b'{"a": 1}'), {'a': 1})
        cases = [
            b'{"a": 1, "a": 2}',
            b'{"a": NaN}',
            b'\xff\xfe',
            b'not json',
        ]
        for raw in cases:
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                parse_request_json(raw)

    def test_parse_job_request(self) -> None:
        self.assertEqual(
            parse_job_request({'task': 'monte_carlo@1', 'params': {'points': 1}}, 2),
            ('monte_carlo@1', {'points': 1}, 0, 1),
        )
        self.assertEqual(
            parse_job_request({'task': 't@1', 'params': {}, 'priority': 9, 'slots': 2}, 2),
            ('t@1', {}, 9, 2),
        )
        bad: list[object] = [
            [],
            {'task': 't@1'},
            {'task': 't@1', 'params': []},
            {'task': 't@1', 'params': {}, 'extra': 1},
            {'task': 't@1', 'params': {}, 'priority': True},
            {'task': 't@1', 'params': {}, 'priority': 10},
            {'task': 't@1', 'params': {}, 'slots': 0},
            {'task': 't@1', 'params': {}, 'slots': 3},
            {'task': 1, 'params': {}},
        ]
        for value in bad:
            with self.subTest(value=value), self.assertRaises(ValueError):
                parse_job_request(value, 2)

    def test_truncate_detail(self) -> None:
        self.assertIsNone(truncate_detail(None))
        self.assertEqual(truncate_detail('abc'), 'abc')
        long_detail = truncate_detail('x' * 5000)
        assert long_detail is not None
        self.assertEqual(len(long_detail), 4000)


if __name__ == '__main__':
    unittest.main()
