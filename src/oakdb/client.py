"""The client: connect to an engine, run statements, read their results and insert rows."""

import contextlib
import datetime
import enum
import importlib

import grpc

from ._proto import engine_pb2 as pb
from ._proto import engine_pb2_grpc

DEFAULT_ADDRESS = "localhost:7878"
MAX_MESSAGE = 64 << 20  # the largest message accepted from the engine, in bytes
EPOCH = datetime.datetime(1970, 1, 1, tzinfo=datetime.timezone.utc)

# The Column field that holds each column type's values.
FIELDS = {
    pb.COLUMN_TYPE_I8: "i32s",
    pb.COLUMN_TYPE_I16: "i32s",
    pb.COLUMN_TYPE_I32: "i32s",
    pb.COLUMN_TYPE_I64: "i64s",
    pb.COLUMN_TYPE_U8: "u32s",
    pb.COLUMN_TYPE_U16: "u32s",
    pb.COLUMN_TYPE_U32: "u32s",
    pb.COLUMN_TYPE_U64: "u64s",
    pb.COLUMN_TYPE_F32: "f32s",
    pb.COLUMN_TYPE_F64: "f64s",
    pb.COLUMN_TYPE_BOOL: "bools",
    pb.COLUMN_TYPE_TIME: "u64s",
    pb.COLUMN_TYPE_TEXT: "strings",
    pb.COLUMN_TYPE_BLOB: "bytes",
}

# The numpy type of each column type; TIME's depends on its unit, in UNITS.
NUMPY_TYPES = {
    pb.COLUMN_TYPE_I8: "int8",
    pb.COLUMN_TYPE_I16: "int16",
    pb.COLUMN_TYPE_I32: "int32",
    pb.COLUMN_TYPE_I64: "int64",
    pb.COLUMN_TYPE_U8: "uint8",
    pb.COLUMN_TYPE_U16: "uint16",
    pb.COLUMN_TYPE_U32: "uint32",
    pb.COLUMN_TYPE_U64: "uint64",
    pb.COLUMN_TYPE_F32: "float32",
    pb.COLUMN_TYPE_F64: "float64",
    pb.COLUMN_TYPE_BOOL: "bool",
    pb.COLUMN_TYPE_TEXT: "object",
    pb.COLUMN_TYPE_BLOB: "object",
}

# Each TIME unit: its length in nanoseconds, and its numpy name.
UNITS = {
    pb.TIME_UNIT_DAYS: (86_400_000_000_000, "D"),
    pb.TIME_UNIT_HOURS: (3_600_000_000_000, "h"),
    pb.TIME_UNIT_MINUTES: (60_000_000_000, "m"),
    pb.TIME_UNIT_SECONDS: (1_000_000_000, "s"),
    pb.TIME_UNIT_MILLISECONDS: (1_000_000, "ms"),
    pb.TIME_UNIT_MICROSECONDS: (1_000, "us"),
    pb.TIME_UNIT_NANOSECONDS: (1, "ns"),
}


class ErrorCode(enum.IntEnum):
    """Why a request failed. The engine sends all but the last two."""

    SYNTAX = 1
    INVALID = 2
    TABLE_NOT_FOUND = 3
    TABLE_ALREADY_EXISTS = 4
    RESULT_TOO_LARGE = 5
    INTERNAL = 6
    COLUMN_NOT_FOUND = 7
    TYPE_MISMATCH = 8
    COLUMN_MISMATCH = 9
    COLUMN_NOT_NULLABLE = 10
    OUT_OF_RANGE = 11
    FUNCTION_NOT_FOUND = 12
    FUNCTION_ALREADY_EXISTS = 13
    UNAVAILABLE = 1000  # the engine couldn't be reached, or the connection broke
    UNSUPPORTED = 1001  # the engine is older than this client and lacks the request


class Error(Exception):
    """A request that failed: its code, and the engine's message."""

    def __init__(self, code: ErrorCode, message: str):
        super().__init__(f"{code.name}: {message}")
        self.code = code
        self.message = message


class Result:
    """What a statement returned: its statistics, and its rows or text if it has any."""

    def __init__(self):
        self.rows_affected = 0  # rows inserted or deleted
        self.rows_returned = 0
        self.elapsed = 0.0  # seconds the engine took
        self.names: list[str] = []
        self.text: str | None = None  # an EXPLAIN's plan
        self._schema = []  # each column's ColumnSchema
        # Kept as the engine sent them (TIME as integers), and converted only when asked for.
        self._values: list[list] = []  # each column's values
        self._nulls: list[set[int]] = []  # each column's NULL rows

    def rows(self) -> list[tuple]:
        """The rows, as tuples."""
        return list(zip(*self.columns().values()))

    def columns(self) -> dict[str, list]:
        """Each column's name and its values, with TIME as datetime in UTC and NULL as None."""
        return {name: self._python(i) for i, name in enumerate(self.names)}

    def numpy(self) -> dict:
        """Each column's name and its values as a numpy array; TIME as datetime64. A column with
        NULLs is a masked array."""
        np = need("numpy")
        arrays = {}
        for i, name in enumerate(self.names):
            column = self._schema[i]
            if column.type == pb.COLUMN_TYPE_TIME:
                array = np.array(self._values[i], dtype="int64").astype(f"datetime64[{UNITS[column.time_unit][1]}]")
            else:
                array = np.array(self._values[i], dtype=NUMPY_TYPES[column.type])
            if self._nulls[i]:
                mask = np.zeros(len(array), dtype=bool)
                mask[list(self._nulls[i])] = True
                array = np.ma.array(array, mask=mask)
            arrays[name] = array
        return arrays

    def pandas(self):
        """The rows as a pandas DataFrame."""
        pd = need("pandas")
        arrays = self.numpy()
        # A masked array's tolist() gives None for NULLs, which pandas understands.
        return pd.DataFrame({name: a.tolist() if hasattr(a, "mask") else a for name, a in arrays.items()})

    def _python(self, i: int) -> list:
        values = self._values[i]
        column = self._schema[i]
        if column.type == pb.COLUMN_TYPE_TIME:
            nanos = UNITS[column.time_unit][0]
            # datetime only goes down to microseconds: TIME(ns) loses its last 3 digits here.
            values = [EPOCH + datetime.timedelta(microseconds=v * nanos // 1000) for v in values]
        if self._nulls[i]:  # a NULL row still has a value, which is meaningless
            values = [None if row in self._nulls[i] else v for row, v in enumerate(values)]
        return values

    def _add(self, message) -> None:
        """Adds one streamed message: the first has the schema, any has rows, the last has the statistics."""
        if message.HasField("text"):
            self.text = (self.text or "") + message.text
        if message.HasField("rows"):
            if message.rows.HasField("schema"):
                self._schema = list(message.rows.schema.columns)
                self.names = [c.name for c in self._schema]
                self._values = [[] for _ in self._schema]
                self._nulls = [set() for _ in self._schema]
            for i, column in enumerate(message.rows.batch.columns):
                # null_rows count from this message's first row: shift them past the rows so far.
                start = len(self._values[i])
                self._nulls[i].update(start + row for row in column.null_rows)
                # The values sit in whichever of the Column's fields (f64s, strings, ...) is set.
                self._values[i].extend(getattr(column, column.WhichOneof("values")).values)
        if message.HasField("statistics"):
            self.rows_affected = message.statistics.rows_affected
            self.rows_returned = message.statistics.rows_returned
            self.elapsed = message.statistics.elapsed_nanos / 1e9


class Client:
    """A connection to an engine. Safe to share between threads."""

    def __init__(self, address: str = DEFAULT_ADDRESS):
        self._channel = grpc.insecure_channel(address, options=[("grpc.max_receive_message_length", MAX_MESSAGE)])
        self._engine = engine_pb2_grpc.EngineServiceStub(self._channel)

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    def close(self) -> None:
        self._channel.close()

    def execute(self, statement: str) -> Result:
        """Runs one statement, ending in ;, and returns its result, streamed, so any size fits."""
        result = Result()
        with calling():
            request = pb.ExecuteStatementStreamingRequest(statement=statement)
            for response in self._engine.ExecuteStatementStreaming(request):
                if response.HasField("error"):
                    raise error(response.error)  # rows sent before an error aren't a result
                result._add(response.result)
        return result

    # The same as execute: reads better for a SELECT.
    query = execute

    def insert(self, table: str, columns: dict, batch_rows: int = 50_000) -> int:
        """Adds rows to table, given as columns: each column's name and its values, as a list or a
        numpy array. TIME takes datetimes (naive ones are UTC) or integers in the column's unit.
        None, or a masked array's masked value, is NULL, and so is a nullable column left out.

        Sends batch_rows rows per request. Each request is added whole or not at all, but if one
        fails, the ones before it stay. Returns how many rows were added."""
        # The engine wants each column's exact type. A query with no rows still has the table's
        # schema, already in the form DirectInsert takes.
        types = {c.name: c for c in self.execute(f"SELECT * FROM {table} LIMIT 0;")._schema}
        unknown = columns.keys() - types.keys()
        if unknown:
            raise Error(ErrorCode.COLUMN_NOT_FOUND, f"{table} has no column {', '.join(sorted(unknown))}")
        lengths = {len(values) for values in columns.values()}
        if len(lengths) > 1:
            raise ValueError("every column needs the same number of values")
        rows = lengths.pop() if lengths else 0

        # Columns left out aren't checked here: the engine makes nullable ones NULL, and refuses the
        # others with COLUMN_MISMATCH.
        schema = pb.Schema(columns=[types[name] for name in columns])
        added = 0
        for start in range(0, rows, batch_rows):
            # Slicing before converting keeps only one batch's Python values in memory at a time.
            batch = pb.Batch(columns=[column(types[name], values[start:start + batch_rows])
                                      for name, values in columns.items()])
            with calling():
                response = self._engine.DirectInsert(
                    pb.DirectInsertRequest(table=table, rows=pb.RowSet(schema=schema, batch=batch)))
            if response.HasField("error"):
                raise error(response.error)
            added += response.statistics.rows_affected
        return added


def connect(address: str = DEFAULT_ADDRESS) -> Client:
    """Connects to the engine at address, as host:port."""
    return Client(address)


def column(schema, values):
    """values as a Column of schema's type, with None as NULL."""
    if schema.type == pb.COLUMN_TYPE_TIME:
        values = ticks(values, UNITS[schema.time_unit])
    elif hasattr(values, "tolist"):  # a numpy array: protobuf takes plain Python values
        values = values.tolist()
    # One Column message per column; extend() fills the field that matches the type.
    field = FIELDS[schema.type]
    proto = pb.Column(null_rows=[row for row, v in enumerate(values) if v is None])
    if proto.null_rows:  # a NULL row still needs a value, which the engine ignores
        zero = {"strings": "", "bytes": b""}.get(field, 0)
        values = [zero if v is None else v for v in values]
    getattr(proto, field).values.extend(values)
    return proto


def ticks(values, unit) -> list[int]:
    """TIME values as integers of unit, from datetimes, datetime64s or integers. None stays None."""
    nanos, name = unit
    if hasattr(values, "dtype"):
        if values.dtype.kind == "M":
            values = values.astype(f"datetime64[{name}]").astype("int64")
        return values.tolist()
    return [since_epoch(v) // nanos if isinstance(v, datetime.datetime) else v for v in values]


def since_epoch(moment: datetime.datetime) -> int:
    """Nanoseconds since 1970 UTC; a naive datetime is taken as UTC."""
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=datetime.timezone.utc)
    # Integer division in microseconds, so no float rounding creeps in.
    return (moment - EPOCH) // datetime.timedelta(microseconds=1) * 1000


def error(message) -> Error:
    """An engine's Error message as an Error. A code this client doesn't know yet is INVALID."""
    try:
        code = ErrorCode(message.code)
    except ValueError:  # a newer engine's code: the proto says any other failure is INVALID
        code = ErrorCode.INVALID
    return Error(code, message.message)


@contextlib.contextmanager
def calling():
    """Turns gRPC's failures into Errors."""
    try:
        yield
    except grpc.RpcError as e:
        if e.code() == grpc.StatusCode.UNIMPLEMENTED:
            raise Error(ErrorCode.UNSUPPORTED, "not supported by this engine: it's older than this client") from None
        raise Error(ErrorCode.UNAVAILABLE, e.details() or e.code().name) from None


def need(module: str):
    """Imports an optional dependency, or says how to install it."""
    try:
        return importlib.import_module(module)
    except ImportError:
        raise ImportError(f"this needs {module}: pip install 'oakdb-client[{module}]'") from None
