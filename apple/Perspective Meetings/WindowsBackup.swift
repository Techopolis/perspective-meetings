import CryptoKit
import Foundation
import SQLite3
import zlib

// Read only the local components produced by Community Access's 2.0.0 exporter.
// No paths are extracted, no SQL from the archive is executed and no account is contacted.
enum WindowsBackup {
    static let limit = 32 * 1024 * 1024
    private static let libraryName = "local/library.sqlite3"
    private static let calendarName = "local/calendar.sqlite3"
    enum Failure: LocalizedError {
        case invalid, unsupportedTime, noLocal
        var errorDescription: String? {
            switch self {
            case .invalid: "Choose a trusted Windows 2.0.0 backup. Check its format, size and integrity."
            case .unsupportedTime: "An event has a missing or ambiguous local time. Check the Windows time zone."
            case .noLocal: "No local library or calendar was found. Account exports cannot be recovered here."
            }
        }
    }

    static func decode(_ data: Data, zone: TimeZone) throws -> AppleBackup {
        guard data.count <= limit else { throw Failure.invalid }
        let files: [String: Data]
        if data.starts(with: "SQLite format 3\0".utf8) {
            guard data.count >= 100 else { throw Failure.invalid }
            switch String(decoding: data[68..<72], as: UTF8.self) {
            case "PMLB": files = [libraryName: data]
            case "PMCA": files = [calendarName: data]
            default: throw Failure.invalid
            }
        } else {
            files = try components(data)
        }
        var library: MeetingArchive?
        var trash = Set<UUID>()
        if let bytes = files[libraryName] {
            library = try database(bytes, application: 0x504D_4C42, version: 1) { db in
                let groups = try db.rows("SELECT id,name,parent_id FROM folders").map {
                    MeetingArchive.Group(id: try uuid($0[0]), name: $0[1], parentID: try optionalID($0[2]))
                }
                let meetings = try db.rows("SELECT id,name,url,folder_id,deleted FROM meetings").map { row in
                    let id = try uuid(row[0])
                    guard ["0", "1"].contains(row[4]) else { throw Failure.invalid }
                    if row[4] == "1" { trash.insert(id) }
                    return MeetingArchive.Meeting(
                        id: id, name: row[1], link: row[2],
                        folderID: try optionalID(row[3]))
                }
                return MeetingArchive(version: 1, folders: groups, meetings: meetings)
            }
        }
        let calendar = try files[calendarName].map { bytes in
            try database(bytes, application: 0x504D_4341, version: 4) { db in
                try events(db, zone: zone)
            }
        }
        guard calendar != nil || library != nil else { throw Failure.noLocal }
        let result = AppleBackup(
            id: UUID(), backupVersion: 1, library: library, trashed: trash, calendar: calendar)
        return try AppleBackup.decode(JSONEncoder().encode(result))
    }

    private static func uuid(_ text: String) throws -> UUID {
        guard let value = UUID(uuidString: text) else { throw Failure.invalid }
        return value
    }

    private static func optionalID(_ text: String) throws -> UUID? {
        text.isEmpty ? nil : try uuid(text)
    }

    private struct Manifest: Decodable {
        let format: Int
        let files: [String: String]
    }

    // Python ZipFile writes known sizes, no data descriptors, no ZIP64 for these bounded files.
    private static func components(_ data: Data) throws -> [String: Data] {
        func number(_ pos: Int, _ width: Int = 4) throws -> Int {
            guard pos >= 0, pos + width <= data.count else { throw Failure.invalid }
            return data[pos..<(pos + width)].reversed().reduce(0) { ($0 << 8) | Int($1) }
        }
        let end = data.count - 22
        guard end >= 0, try number(end) == 0x0605_4b50, try number(end + 4) == 0,
            try number(end + 20, 2) == 0
        else { throw Failure.invalid }
        let count = try number(end + 10, 2)
        let directory = try number(end + 16)
        guard (1...10000).contains(count), try number(end + 8, 2) == count,
            try directory + number(end + 12) == end
        else { throw Failure.invalid }
        var cursor = directory
        var total = 0
        var files = [String: Data]()
        var hashes = [String: String]()
        for _ in 0..<count {
            guard try number(cursor) == 0x0201_4b50 else { throw Failure.invalid }
            let start = try number(cursor + 42)
            let size = try number(cursor + 24)
            let compressed = try number(cursor + 20)
            let method = try number(cursor + 10, 2)
            let nameLength = try number(cursor + 28, 2)
            let nameStart = cursor + 46
            let payload = try start + 30 + nameLength + number(start + 28, 2)
            total += size
            guard size > 0, total <= limit, payload + compressed <= directory, nameStart + nameLength <= end,
                try number(start) == 0x0403_4b50, try number(start + 6, 2) & ~0x800 == 0,
                try number(start + 8, 2) == method, try number(start + 18) == compressed,
                try number(start + 22) == size, try number(start + 26, 2) == nameLength,
                data[start + 30..<start + 30 + nameLength] == data[nameStart..<nameStart + nameLength],
                let name = String(data: data[nameStart..<nameStart + nameLength], encoding: .utf8),
                hashes[name] == nil, files[name] == nil
            else { throw Failure.invalid }
            let input = data.subdata(in: payload..<payload + compressed)
            let output: Data
            switch method {
            case 0 where input.count == size: output = input
            case 8: output = try inflateRaw(input, size: size)
            default: throw Failure.invalid
            }
            if name != "manifest.json" {
                hashes[name] = SHA256.hash(data: output).map { String(format: "%02x", $0) }.joined()
            }
            if [libraryName, calendarName, "manifest.json"].contains(name) { files[name] = output }
            cursor = try nameStart + nameLength + number(cursor + 30, 2) + number(cursor + 32, 2)
        }
        guard cursor == end, let bytes = files.removeValue(forKey: "manifest.json"), bytes.count <= 1_048_576,
            let manifest = try? JSONDecoder().decode(Manifest.self, from: bytes),
            manifest.format == 1, manifest.files == hashes
        else { throw Failure.invalid }
        return files
    }

    private static func inflateRaw(_ input: Data, size: Int) throws -> Data {
        var stream = z_stream()
        guard inflateInit2_(&stream, -MAX_WBITS, ZLIB_VERSION, Int32(MemoryLayout<z_stream>.size)) == Z_OK
        else { throw Failure.invalid }
        defer { inflateEnd(&stream) }
        var output = Data(count: size)
        try input.withUnsafeBytes { source in
            try output.withUnsafeMutableBytes { target in
                stream.next_in = UnsafeMutablePointer(mutating: source.bindMemory(to: Bytef.self).baseAddress)
                stream.avail_in = uInt(input.count)
                stream.next_out = target.bindMemory(to: Bytef.self).baseAddress
                stream.avail_out = uInt(size)
                guard inflate(&stream, Z_FINISH) == Z_STREAM_END, stream.avail_in == 0, stream.avail_out == 0
                else { throw Failure.invalid }
            }
        }
        return output
    }

    private struct Database {
        let connection: OpaquePointer
        func rows(_ sql: String) throws -> [[String]] {
            var query: OpaquePointer?
            guard sqlite3_prepare_v2(connection, sql, -1, &query, nil) == SQLITE_OK, let query else {
                throw Failure.invalid
            }
            defer { sqlite3_finalize(query) }
            var result = [[String]]()
            var bytes = 0
            while true {
                switch sqlite3_step(query) {
                case SQLITE_DONE: return result
                case SQLITE_ROW:
                    guard result.count < 100000 else { throw Failure.invalid }
                    var row = [String]()
                    for index in 0..<sqlite3_column_count(query) {
                        guard let text = sqlite3_column_text(query, index) else {
                            row.append("")
                            continue
                        }
                        let length = Int(sqlite3_column_bytes(query, index))
                        bytes += length
                        guard bytes <= limit,
                            let value = String(
                                bytes: UnsafeBufferPointer(start: text, count: length),
                                encoding: .utf8)
                        else { throw Failure.invalid }
                        row.append(value)
                    }
                    result.append(row)
                default: throw Failure.invalid
                }
            }
        }
    }

    private static func database<T>(
        _ data: Data, application: Int, version: Int,
        read: (Database) throws -> T
    ) throws -> T {
        var copy = data
        guard copy.count >= 100 else { throw Failure.invalid }
        let length = Int64(copy.count)
        return try copy.withUnsafeMutableBytes { buffer in
            var handle: OpaquePointer?
            defer { sqlite3_close(handle) }
            guard sqlite3_open(":memory:", &handle) == SQLITE_OK, let handle else { throw Failure.invalid }
            guard
                sqlite3_deserialize(
                    handle, "main", buffer.bindMemory(to: UInt8.self).baseAddress,
                    length, length, UInt32(SQLITE_DESERIALIZE_READONLY)) == SQLITE_OK,
                sqlite3_exec(handle, "PRAGMA trusted_schema=OFF; PRAGMA query_only=ON;", nil, nil, nil)
                    == SQLITE_OK
            else { throw Failure.invalid }
            sqlite3_limit(handle, SQLITE_LIMIT_LENGTH, Int32(limit))
            let db = Database(connection: handle)
            guard try db.rows("PRAGMA application_id") == [[String(application)]],
                try db.rows("PRAGMA user_version") == [[String(version)]],
                try db.rows(
                    "SELECT name FROM sqlite_master WHERE type NOT IN ('table','index') OR upper(sql) LIKE '%VIRTUAL TABLE%'"
                ).isEmpty,
                try db.rows("PRAGMA quick_check(1)") == [["ok"]]
            else { throw Failure.invalid }
            return try read(db)
        }
    }

    private static func events(_ db: Database, zone: TimeZone) throws -> CalendarBackup {
        var leads = [UUID: Set<Int>]()
        for row in try db.rows(
            "SELECT event_id,lead_minutes FROM reminders WHERE state='pending' AND snooze_until IS NULL")
        {
            guard let lead = Int(row[1]), (0...10080).contains(lead) else { throw Failure.invalid }
            leads[try uuid(row[0]), default: []].insert(lead)
        }
        var calendar = Calendar(identifier: .gregorian)
        calendar.timeZone = zone
        let format = DateFormatter()
        format.locale = Locale(identifier: "en_US_POSIX")
        format.timeZone = zone
        format.dateFormat = "yyyy-MM-dd HH:mm"
        func date(_ day: String, _ time: String) throws -> Date {
            let text = day + " " + time
            guard let value = format.date(from: text), format.string(from: value) == text else {
                throw Failure.unsupportedTime
            }
            let parts = calendar.dateComponents([.hour, .minute], from: value)
            guard
                calendar.date(
                    bySettingHour: parts.hour!, minute: parts.minute!, second: 0,
                    of: value, repeatedTimePolicy: .first)
                    == calendar.date(
                        bySettingHour: parts.hour!, minute: parts.minute!, second: 0,
                        of: value, repeatedTimePolicy: .last)
            else { throw Failure.unsupportedTime }
            return value
        }
        var result = [Schedule]()
        var series = [UUID: [Schedule]]()
        for row in try db.rows(
            "SELECT id,title,event_date,start_time,end_time,overnight,meeting_link,series_id FROM events ORDER BY event_date,start_time,id"
        ) {
            let id = try uuid(row[0])
            let start = try date(row[2], row[3])
            let endDay: String
            if row[5] == "1" {
                guard let next = calendar.date(byAdding: .day, value: 1, to: start) else { throw Failure.invalid }
                endDay = String(format.string(from: next).prefix(10))
            } else {
                endDay = row[2]
            }
            let alerts = (leads[id] ?? []).sorted()
            let event = Schedule(
                id: id, title: row[1], link: row[6], start: start, end: try date(endDay, row[4]),
                zone: zone.identifier, lead: alerts.first ?? -1, additionalLeads: Array(alerts.dropFirst()))
            guard event.valid else { throw Failure.invalid }
            if let key = try optionalID(row[7]) {
                series[key, default: []].append(event)
            } else {
                result.append(event)
            }
        }
        for row in try db.rows("SELECT id,frequency,interval,occurrence_count FROM event_series ORDER BY id") {
            let id = try uuid(row[0])
            guard let members = series.removeValue(forKey: id), var first = members.first else { continue }
            guard let interval = Int(row[2]), let count = Int(row[3]), ["daily", "weekly"].contains(row[1]) else {
                throw Failure.invalid
            }
            first.id = id
            first.frequency = row[1] == "daily" ? .daily : .weekly
            first.repeatInterval = interval
            first.count = count
            let expected = first.occurrences()
            // Keep exceptions, different reminder sets and DST duration changes as individual records.
            if expected.count == members.count
                && zip(expected, members).allSatisfy({ pair in
                    var single = pair.0
                    single.id = pair.1.id
                    single.frequency = .once
                    single.repeatInterval = nil
                    single.count = 2
                    return single == pair.1
                })
            {
                result.append(first)
            } else {
                result += members
            }
        }
        guard series.isEmpty else { throw Failure.invalid }
        return CalendarBackup(calendarVersion: 1, events: result)
    }
}
