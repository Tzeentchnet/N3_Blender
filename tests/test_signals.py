from __future__ import annotations

import struct
import unittest
from hashlib import sha256
from unittest import mock

from n3_blender.errors import N3FormatError
from n3_blender.signals import (
    AS_EMPTY_SENTINEL,
    AS_FORMAT_PROFILE,
    AS_MAX_GROUPS,
    AS_MAX_PARAMETER_WORDS,
    AS_MAX_RECORDS,
    INFO_FORMAT_PROFILE,
    INFO_MAX_ROWS,
    INFO_ROW_SIZE,
    SIGNAL_BYTE_ORDER,
    SIGNAL_MAX_SOURCE_SIZE,
    SignalBudgetError,
    parse_as,
    parse_info,
)


def _record(kind, time_word, bounded_word, words=(), tail=bytes(16)):
    return kind, time_word, bounded_word, tuple(words), tail


def _make_as(
    groups=(),
    *,
    header_opaque=bytes(512),
    list64=(),
    arrays=((), ()),
):
    assert len(header_opaque) == 512
    data = bytearray(struct.pack(">II", 101, len(groups)) + header_opaque)
    for group in groups:
        if isinstance(group, int):
            assert group in (0, AS_EMPTY_SENTINEL)
            data.extend(struct.pack(">I", group))
            continue
        data.extend(struct.pack(">I", len(group)))
        table_offset = len(data)
        data.extend(bytes(8 * len(group)))
        for index, (kind, time_word, bounded_word, words, tail) in enumerate(group):
            assert len(tail) == 16
            struct.pack_into(">II", data, table_offset + 8 * index, kind, len(data))
            data.extend(struct.pack(">iiI", time_word, bounded_word, len(words)))
            for word in words:
                data.extend(struct.pack(">I", word))
            data.extend(tail)
    data.extend(struct.pack(">I", len(list64)))
    for block in list64:
        assert len(block) == 64
        data.extend(block)
    assert len(arrays) == 2
    for array in arrays:
        data.extend(struct.pack(">I", len(array)))
        for word in array:
            data.extend(struct.pack(">I", word))
    return bytes(data)


def _row(type_id, index_value, attribute, middle=bytes(16), tail=bytes(58)):
    return type_id, index_value, attribute, middle, tail


def _make_info(
    rows=(),
    *,
    header_word=bytes(4),
    header_opaque=bytes(512),
    suffix=b"",
):
    assert len(header_word) == 4
    assert len(header_opaque) == 512
    data = bytearray(
        struct.pack(">I", 100)
        + header_word
        + struct.pack(">I", len(rows))
        + header_opaque
    )
    for type_id, index_value, attribute, middle, tail in rows:
        assert len(middle) == 16
        assert len(tail) == 58
        data.extend(struct.pack(">ii", type_id, index_value))
        data.extend(middle)
        data.extend(struct.pack(">i", attribute))
        data.extend(tail)
    data.extend(suffix)
    return bytes(data)


def _set_u32(data, offset, value):
    changed = bytearray(data)
    struct.pack_into(">I", changed, offset, value)
    return bytes(changed)


class SignalAssertions(unittest.TestCase):
    def assert_opaque(self, item, source, offset, data):
        self.assertEqual(item.offset, offset)
        self.assertEqual(item.size, len(data))
        self.assertEqual(item.end, offset + len(data))
        self.assertEqual(item.data, data)
        self.assertEqual(source[offset : item.end], data)
        self.assertEqual(item.sha256, sha256(data).hexdigest())


class ASTests(SignalAssertions):
    def test_preserves_order_status_parameters_offsets_and_opaque_ranges(self) -> None:
        header = bytes(range(256)) * 2
        tails = tuple(bytes([0xA0 + index]) * 16 for index in range(4))
        blocks = (bytes(range(64)), bytes(reversed(range(64))))
        arrays = ((0x01020304, 0xFFFFFFFF), (0x80000000,))
        data = _make_as(
            (
                (
                    _record(3, 10, 0, (0x12345678, 0, 0xFFFFFFFF), tails[0]),
                    _record(95, 10, 15, (0x80000000,), tails[1]),
                    _record(41, 2, 7, (), tails[2]),
                ),
                0,
                AS_EMPTY_SENTINEL,
                (_record(42, -1, 16, (0xABCDEF01,), tails[3]),),
            ),
            header_opaque=header,
            list64=blocks,
            arrays=arrays,
        )

        signal = parse_as(data, label="synthetic.as")

        self.assertEqual(signal.format_profile, AS_FORMAT_PROFILE)
        self.assertEqual(signal.version, 101)
        self.assertEqual(signal.byte_order, SIGNAL_BYTE_ORDER)
        self.assertEqual(signal.source_label, "synthetic.as")
        self.assertEqual(signal.source_size, len(data))
        self.assertEqual(signal.source_sha256, sha256(data).hexdigest())
        self.assertIs(signal.source_bytes, data)
        self.assert_opaque(signal.header_opaque, data, 8, header)
        self.assertEqual(signal.group_count, 4)
        self.assertEqual(signal.record_count, 4)
        self.assertEqual(signal.filtered_record_count, 1)
        self.assertEqual(signal.empty_group_count, 2)
        self.assertEqual(signal.sentinel_group_count, 1)

        first, empty, sentinel, last = signal.groups
        self.assertEqual(tuple(group.ordinal for group in signal.groups), (0, 1, 2, 3))
        self.assertEqual(first.offset, 520)
        self.assertEqual(first.table_offset, 524)
        self.assertEqual(first.declared_record_count, 3)
        self.assertFalse(first.is_empty)
        self.assertFalse(first.is_sentinel)
        self.assertEqual(tuple(record.ordinal for record in first.records), (0, 1, 2))
        self.assertEqual(tuple(record.kind for record in first.records), (3, 95, 41))
        self.assertEqual(
            tuple(record.time_like_word for record in first.records), (10, 10, 2)
        )
        self.assertEqual(
            tuple(record.table_offset for record in first.records), (524, 532, 540)
        )
        self.assertEqual(first.records[0].offset, 548)
        self.assertEqual(first.records[0].parameter_offset, 560)
        self.assertEqual(first.records[0].parameter_words, (0x12345678, 0, 0xFFFFFFFF))
        self.assertEqual(first.records[0].word_count, 3)
        self.assertEqual(first.records[0].encoded_size, 40)
        self.assertEqual(
            first.records[0].parameter_sha256,
            sha256(struct.pack(">3I", 0x12345678, 0, 0xFFFFFFFF)).hexdigest(),
        )
        self.assertEqual(first.records[2].parameter_sha256, sha256(b"").hexdigest())
        self.assert_opaque(first.records[0].opaque_tail, data, 572, tails[0])
        self.assertNotIn(str(0x12345678), repr(first.records[0]))
        for record in (*first.records, *last.records):
            self.assertEqual(
                record.source_sha256,
                sha256(
                    data[record.offset : record.offset + record.encoded_size]
                ).hexdigest(),
            )
        for group in signal.groups:
            self.assertEqual(
                group.source_sha256,
                sha256(
                    data[group.offset : group.offset + group.encoded_size]
                ).hexdigest(),
            )
        self.assertEqual(empty.offset, first.offset + first.encoded_size)
        self.assertTrue(empty.is_empty)
        self.assertFalse(empty.is_sentinel)
        self.assertEqual(empty.declared_record_count, 0)
        self.assertIsNone(empty.table_offset)
        self.assertEqual(empty.records, ())
        self.assertEqual(sentinel.offset, empty.offset + 4)
        self.assertTrue(sentinel.is_empty)
        self.assertTrue(sentinel.is_sentinel)
        self.assertEqual(sentinel.declared_record_count, AS_EMPTY_SENTINEL)
        self.assertIsNone(sentinel.table_offset)
        self.assertEqual(sentinel.records, ())
        self.assertEqual(last.offset, sentinel.offset + 4)
        self.assertTrue(last.records[0].filtered)
        self.assertEqual(last.records[0].authoring_schema_status, "unsupported")

        footer = signal.footer
        self.assertEqual(signal.records_end, last.offset + last.encoded_size)
        self.assertEqual(footer.offset, signal.records_end)
        self.assertEqual(footer.list64.count_offset, footer.offset)
        self.assertEqual((footer.list64.count, footer.list64.element_size), (2, 64))
        self.assert_opaque(
            footer.list64.values, data, footer.offset + 4, b"".join(blocks)
        )
        first_array, second_array = footer.arrays
        self.assertEqual(first_array.count_offset, footer.list64.values.end)
        self.assertEqual((first_array.count, first_array.element_size), (2, 4))
        self.assert_opaque(
            first_array.values,
            data,
            first_array.count_offset + 4,
            struct.pack(">2I", *arrays[0]),
        )
        self.assertEqual(second_array.count_offset, first_array.values.end)
        self.assertEqual((second_array.count, second_array.element_size), (1, 4))
        self.assert_opaque(
            second_array.values,
            data,
            second_array.count_offset + 4,
            struct.pack(">I", *arrays[1]),
        )
        self.assertEqual(footer.encoded_size, len(data) - footer.offset)
        self.assertEqual(
            footer.source_sha256, sha256(data[footer.offset :]).hexdigest()
        )

    def test_filter_and_schema_status_are_independent_and_do_not_discard(self) -> None:
        data = _make_as(
            (
                (
                    _record(0, 0, 0),
                    _record(38, 0, 15),
                    _record(41, 0, -1),
                    _record(42, 0, 16),
                    _record(95, -1, 0),
                    _record(95, 0, 0, (0xFEEDFACE,)),
                    _record(0, 0x7FFFFFFF, 0),
                ),
            )
        )
        signal = parse_as(data)
        group = signal.groups[0]

        self.assertEqual(len(group.records), 7)
        self.assertEqual(group.declared_record_count, 7)
        self.assertEqual(
            tuple(record.filtered for record in group.records),
            (False, False, True, True, True, False, False),
        )
        self.assertEqual(
            tuple(record.authoring_schema_status for record in group.records),
            (
                "known",
                "known",
                "known",
                "unsupported",
                "unsupported",
                "unsupported",
                "known",
            ),
        )
        self.assertEqual(group.records[5].parameter_words, (0xFEEDFACE,))
        self.assertEqual(group.filtered_record_count, 3)
        self.assertEqual(signal.filtered_record_count, 3)
        self.assertFalse(group.is_empty)
        filtered_only = parse_as(_make_as(((_record(95, -1, 0),),))).groups[0]
        self.assertEqual(filtered_only.filtered_record_count, 1)
        self.assertFalse(filtered_only.is_empty)

    def test_zero_and_maximum_groups_and_empty_footer(self) -> None:
        empty = parse_as(_make_as())
        self.assertEqual(empty.groups, ())
        self.assertEqual(empty.records_end, 520)
        self.assertEqual(empty.footer.encoded_size, 12)
        self.assertEqual(empty.footer.list64.count, 0)
        self.assertEqual(tuple(array.count for array in empty.footer.arrays), (0, 0))
        self.assertEqual(empty.footer.arrays[1].values.end, empty.source_size)

        full = parse_as(_make_as((0,) * AS_MAX_GROUPS))
        self.assertEqual(full.group_count, AS_MAX_GROUPS)
        self.assertEqual(full.empty_group_count, AS_MAX_GROUPS)
        self.assertEqual(full.record_count, 0)
        self.assertEqual(full.records_end, 520 + AS_MAX_GROUPS * 4)

    def test_rejects_group_and_record_count_bounds(self) -> None:
        valid = _make_as(((_record(1, 0, 0),),))
        cases = (
            _set_u32(valid, 4, AS_MAX_GROUPS + 1),
            _set_u32(_make_as(), 4, 4),
            _set_u32(valid, 520, AS_MAX_RECORDS + 1),
            _set_u32(valid, 520, 0xFFFFFFFF),
            _set_u32(valid, 520, 100),
        )
        for data in cases:
            with (
                self.subTest(length=len(data), prefix=data[4:8]),
                self.assertRaises(N3FormatError),
            ):
                parse_as(data)

        data = _make_as(
            (
                (_record(1, 0, 0), _record(2, 0, 0)),
                AS_EMPTY_SENTINEL,
                (_record(3, 0, 0),),
            )
        )
        with mock.patch("n3_blender.signals.AS_MAX_RECORDS", 2):
            with self.assertRaisesRegex(N3FormatError, "total record count"):
                parse_as(data)
            sentinel_only = parse_as(_make_as((AS_EMPTY_SENTINEL,)))
            self.assertTrue(sentinel_only.groups[0].is_sentinel)

    def test_preflights_aggregate_record_and_word_limits_before_allocating(
        self,
    ) -> None:
        data = _make_as(((_record(1, 0, 0, (1, 2)),), (_record(2, 0, 0, (3, 4)),)))
        for limits, message in (
            ({"max_groups": 1}, "group count"),
            ({"max_records": 1}, "total record count"),
            ({"max_parameter_words": 3}, "total parameter word count"),
        ):
            with (
                self.subTest(limits=limits),
                mock.patch("n3_blender.signals.ASRecord") as record,
                mock.patch("n3_blender.signals.ASGroup") as group,
                mock.patch("n3_blender.signals.SignalOpaqueRange") as opaque,
                self.assertRaisesRegex(SignalBudgetError, message),
            ):
                parse_as(data, **limits)
            record.assert_not_called()
            group.assert_not_called()
            opaque.assert_not_called()
        parsed = parse_as(data, max_groups=2, max_records=2, max_parameter_words=4)
        self.assertEqual((parsed.group_count, parsed.record_count), (2, 2))
        for value in (-1, True, 1.5):
            with self.subTest(value=value), self.assertRaises(ValueError):
                parse_as(data, max_records=value)

    def test_large_declared_records_and_payload_are_rejected_before_decode(
        self,
    ) -> None:
        data = _make_as(((_record(1, 0, 0),),))
        oversized_records = _set_u32(data, 520, AS_MAX_RECORDS + 2)
        record_offset = struct.unpack_from(">I", data, 528)[0]
        oversized_payload = bytearray(data)
        struct.pack_into(
            ">I", oversized_payload, record_offset + 8, AS_MAX_PARAMETER_WORDS + 1
        )
        oversized_payload[record_offset + 12 : record_offset + 12] = bytes(
            4 * (AS_MAX_PARAMETER_WORDS + 1)
        )
        for raw, message in (
            (oversized_records, "total record count"),
            (oversized_payload, "total parameter word count"),
        ):
            with (
                self.subTest(message=message),
                mock.patch("n3_blender.signals.ASRecord") as record,
                mock.patch("n3_blender.signals.ASGroup") as group,
                mock.patch("n3_blender.signals.SignalOpaqueRange") as opaque,
                self.assertRaisesRegex(SignalBudgetError, message),
            ):
                parse_as(raw)
            record.assert_not_called()
            group.assert_not_called()
            opaque.assert_not_called()

    def test_rejects_invalid_overlapping_and_noncontiguous_offsets(self) -> None:
        valid = _make_as(((_record(1, 5, 0, (1,)), _record(2, 5, 0, (2,))),))
        first, second = parse_as(valid).groups[0].records
        first_pointer = first.table_offset + 4
        second_pointer = second.table_offset + 4
        cases = [
            _set_u32(valid, first_pointer, value)
            for value in (0, first.offset - 1, first.offset + 1, len(valid), 0xFFFFFFFF)
        ]
        cases.extend(
            _set_u32(valid, second_pointer, value)
            for value in (first.offset, second.offset - 1, second.offset + 1)
        )

        # Both records still point to valid data, but the first follows a gap.
        with_gap = bytearray(valid)
        with_gap[first.offset : first.offset] = b"GAP!"
        struct.pack_into(">I", with_gap, first_pointer, first.offset + 4)
        struct.pack_into(">I", with_gap, second_pointer, second.offset + 4)
        cases.append(bytes(with_gap))
        # A gap between records is likewise outside the named profile.
        with_second_gap = bytearray(valid)
        with_second_gap[second.offset : second.offset] = b"GAP!"
        struct.pack_into(">I", with_second_gap, second_pointer, second.offset + 4)
        cases.append(bytes(with_second_gap))
        # Physically contiguous records are not accepted in reversed table order.
        reversed_table = bytearray(valid)
        left = valid[first.table_offset : first.table_offset + 8]
        right = valid[second.table_offset : second.table_offset + 8]
        reversed_table[first.table_offset : first.table_offset + 8] = right
        reversed_table[second.table_offset : second.table_offset + 8] = left
        cases.append(bytes(reversed_table))

        for index, data in enumerate(cases):
            with (
                self.subTest(case=index),
                self.assertRaisesRegex(N3FormatError, "ordered contiguous profile"),
            ):
                parse_as(data)

    def test_rejects_parameter_and_footer_count_bounds_and_trailing_bytes(self) -> None:
        data = _make_as(
            ((_record(3, 2, 1, (0x12345678,)),),),
            list64=(bytes(range(64)),),
            arrays=((1, 2), (3,)),
        )
        signal = parse_as(data)
        record = signal.groups[0].records[0]
        with self.assertRaisesRegex(N3FormatError, "payload and tail"):
            parse_as(_set_u32(data, record.offset + 8, 0xFFFFFFFF))

        count_offsets = (
            signal.footer.list64.count_offset,
            signal.footer.arrays[0].count_offset,
            signal.footer.arrays[1].count_offset,
        )
        for offset in count_offsets:
            with self.subTest(count_offset=offset), self.assertRaises(N3FormatError):
                parse_as(_set_u32(data, offset, 0xFFFFFFFF))
        with self.assertRaisesRegex(N3FormatError, "trailing bytes"):
            parse_as(data + b"\0")

    def test_every_truncated_prefix_fails(self) -> None:
        data = _make_as(
            ((_record(7, 3, 2, (0, 1), b"X" * 16),), 0, AS_EMPTY_SENTINEL),
            list64=(b"Y" * 64,),
            arrays=((0xFFFFFFFF,), (0x12345678,)),
        )
        for length in range(len(data)):
            with self.subTest(length=length), self.assertRaises(N3FormatError):
                parse_as(data[:length])


class InfoTests(SignalAssertions):
    def test_row_budget_is_checked_before_row_allocation(self) -> None:
        data = _make_info((_row(1, 0, 0), _row(2, 0, 0)))
        with (
            mock.patch("n3_blender.signals.InfoRow") as row,
            mock.patch("n3_blender.signals.SignalOpaqueRange") as opaque,
            self.assertRaisesRegex(SignalBudgetError, "INFO row count 2 exceeds 1"),
        ):
            parse_info(data, max_rows=1)
        row.assert_not_called()
        opaque.assert_not_called()
        self.assertEqual(parse_info(data, max_rows=2).row_count, 2)

    def test_preserves_rows_opaque_header_suffix_and_hashes(self) -> None:
        header_word = b"\xff\x01\x80\x00"
        header = bytes(reversed(range(256))) * 2
        middles = (bytes(range(16)), bytes(reversed(range(16))))
        tails = (bytes(range(58)), bytes(reversed(range(58))))
        suffix = struct.pack(">i", 2) + b"\xffopaque-suffix"
        rows = (
            _row(9, 2, 7, middles[0], tails[0]),
            _row(26, -1, -3, middles[1], tails[1]),
            _row(9, 2, 7, middles[0], tails[0]),
        )
        data = _make_info(
            rows, header_word=header_word, header_opaque=header, suffix=suffix
        )

        info = parse_info(data, label="synthetic.info")

        self.assertEqual(info.format_profile, INFO_FORMAT_PROFILE)
        self.assertEqual(info.version, 100)
        self.assertEqual(info.byte_order, SIGNAL_BYTE_ORDER)
        self.assertEqual(info.source_label, "synthetic.info")
        self.assertEqual(info.source_size, len(data))
        self.assertEqual(info.source_sha256, sha256(data).hexdigest())
        self.assertIs(info.source_bytes, data)
        self.assert_opaque(info.header_word, data, 4, header_word)
        self.assert_opaque(info.header_opaque, data, 12, header)
        self.assertEqual(info.row_count, 3)
        self.assertEqual(tuple(row.ordinal for row in info.rows), (0, 1, 2))
        self.assertEqual(
            tuple((row.type_id, row.index_value, row.attribute) for row in info.rows),
            ((9, 2, 7), (26, -1, -3), (9, 2, 7)),
        )
        for ordinal, row in enumerate(info.rows):
            offset = 524 + ordinal * INFO_ROW_SIZE
            self.assertEqual(row.offset, offset)
            self.assertEqual(row.encoded_size, 86)
            self.assert_opaque(row.opaque_middle, data, offset + 8, rows[ordinal][3])
            self.assert_opaque(row.opaque_tail, data, offset + 28, rows[ordinal][4])
            self.assertEqual(
                row.source_sha256,
                sha256(data[offset : offset + INFO_ROW_SIZE]).hexdigest(),
            )
        self.assertEqual(info.rows_end, 524 + 3 * INFO_ROW_SIZE)
        self.assert_opaque(info.suffix, data, info.rows_end, suffix)
        self.assertEqual(info.suffix_count, 2)

    def test_suffix_word_is_optional_signed_and_not_a_validated_layout(self) -> None:
        for suffix in (b"", b"\x80", b"\x80\x01", b"\x80\x01\x02"):
            with self.subTest(suffix=suffix):
                info = parse_info(_make_info(suffix=suffix))
                self.assertIsNone(info.suffix_count)
                self.assertEqual(info.suffix.data, suffix)
        for count, suffix_tail in ((-1, b""), (-0x80000000, b"x"), (0x7FFFFFFF, b"x")):
            suffix = struct.pack(">i", count) + suffix_tail
            with self.subTest(count=count):
                info = parse_info(_make_info(suffix=suffix))
                self.assertEqual(info.suffix_count, count)
                self.assertEqual(info.suffix.data, suffix)

    def test_zero_and_maximum_rows_and_signed_fields(self) -> None:
        self.assertEqual(parse_info(_make_info()).rows, ())
        row = _row(-0x80000000, 0x7FFFFFFF, -0x80000000)
        info = parse_info(_make_info((row,) * INFO_MAX_ROWS))
        self.assertEqual(info.row_count, INFO_MAX_ROWS)
        self.assertEqual(info.rows[-1].offset, 524 + (INFO_MAX_ROWS - 1) * 86)
        self.assertEqual(
            (info.rows[0].type_id, info.rows[0].index_value, info.rows[0].attribute),
            (-0x80000000, 0x7FFFFFFF, -0x80000000),
        )

    def test_rejects_row_count_and_every_truncated_row_prefix(self) -> None:
        data = _make_info((_row(1, 0, 0), _row(2, 3, -1)), suffix=b"opaque")
        rows_end = 524 + 2 * INFO_ROW_SIZE
        for length in range(rows_end):
            with self.subTest(length=length), self.assertRaises(N3FormatError):
                parse_info(data[:length])
        for count in (INFO_MAX_ROWS + 1, 0xFFFFFFFF, 3):
            with self.subTest(count=count), self.assertRaises(N3FormatError):
                parse_info(_set_u32(data, 8, count))


class HeaderAndSizeTests(unittest.TestCase):
    def test_mutable_sources_are_snapshotted(self) -> None:
        for parser, source in (
            (parse_as, _make_as()),
            (parse_info, _make_info()),
        ):
            mutable = bytearray(source)
            parsed = parser(mutable)
            mutable[0] = 0
            self.assertIsInstance(parsed.source_bytes, bytes)
            self.assertEqual(parsed.source_bytes, source)
            self.assertEqual(parsed.source_sha256, sha256(source).hexdigest())

        # A cast view's length is in elements, but the limit is in bytes.
        original = _make_info()
        mutable = bytearray(original)
        parsed = parse_info(memoryview(mutable).cast("I"))
        mutable[4] = 0xFF
        self.assertEqual(parsed.source_bytes, original)
        self.assertEqual(parsed.header_word.data, bytes(4))

    def test_rejects_wrong_version_and_endianness(self) -> None:
        for parser, valid, version in (
            (parse_as, _make_as(), 101),
            (parse_info, _make_info(), 100),
        ):
            little_endian = bytearray(valid)
            struct.pack_into("<I", little_endian, 0, version)
            for damaged in (_set_u32(valid, 0, version + 1), bytes(little_endian)):
                with (
                    self.subTest(parser=parser.__name__, version=damaged[:4]),
                    self.assertRaisesRegex(N3FormatError, "unsupported .* version"),
                ):
                    parser(damaged, label="synthetic")

        little_group_count = bytearray(_make_as((0,)))
        struct.pack_into("<I", little_group_count, 4, 1)
        with self.assertRaises(N3FormatError):
            parse_as(bytes(little_group_count))
        little_row_count = bytearray(_make_info((_row(1, 0, 0),)))
        struct.pack_into("<I", little_row_count, 8, 1)
        with self.assertRaises(N3FormatError):
            parse_info(bytes(little_row_count))

    def test_rejects_source_size_above_named_profile_limit(self) -> None:
        too_large = bytes(SIGNAL_MAX_SOURCE_SIZE + 4)
        for parser in (parse_as, parse_info):
            for source in (too_large, memoryview(too_large).cast("I")):
                with (
                    self.subTest(
                        parser=parser.__name__, source_type=type(source).__name__
                    ),
                    self.assertRaisesRegex(N3FormatError, "exceeds"),
                ):
                    parser(source, label="synthetic")


if __name__ == "__main__":
    unittest.main()
