import Foundation

// Deliberately narrow interchange: a single timed occurrence, no scheduling messages.
enum CalendarFile {
    enum Failure: LocalizedError {
        case unsupported
        var errorDescription: String? {
            "Choose one timed UTC or named-zone event. Only finite daily and weekly repeats are supported. Invitations and all-day events need Calendar."
        }
    }

    private static func formatter() -> DateFormatter {
        let format = DateFormatter()
        format.locale = Locale(identifier: "en_US_POSIX")
        format.timeZone = TimeZone(secondsFromGMT: 0)
        format.dateFormat = "yyyyMMdd'T'HHmmss'Z'"
        return format
    }

    private static func fold(_ line: String) -> String {
        var result = ""
        var width = 0
        for scalar in line.unicodeScalars {
            if width + scalar.utf8.count > 75 {
                result += "\r\n "
                width = 1
            }
            result.unicodeScalars.append(scalar)
            width += scalar.utf8.count
        }
        return result
    }

    static func encode(_ event: Schedule) -> Data {
        let format = formatter()
        let title = event.title.replacingOccurrences(of: "\\", with: "\\\\")
            .replacingOccurrences(of: ",", with: "\\,").replacingOccurrences(of: ";", with: "\\;")
            .components(separatedBy: .newlines).joined(separator: "\\n")
        var lines = [
            "BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//Techopolis//Perspective Meetings//EN",
            "BEGIN:VEVENT", "UID:\(event.id)-\(Int(event.start.timeIntervalSince1970))@perspective",
            "DTSTAMP:" + format.string(from: Date()), "DTSTART:" + format.string(from: event.start),
            "DTEND:" + format.string(from: event.end), "SUMMARY:" + title,
        ]
        if !event.link.isEmpty && event.link.rangeOfCharacter(from: .newlines) == nil {
            lines.append("URL:" + event.link)
        }
        return Data((lines + ["END:VEVENT", "END:VCALENDAR", ""]).map(fold).joined(separator: "\r\n").utf8)
    }

    /// A standard email invitation (iTIP request) that recipients can accept or decline.
    /// Replies go to the organizer by email; the saved event is not updated.
    static func invitation(_ event: Schedule, organizer: String, attendees: [String]) -> Data {
        let format = formatter()
        func text(_ value: String) -> String {
            value.replacingOccurrences(of: "\\", with: "\\\\")
                .replacingOccurrences(of: ",", with: "\\,").replacingOccurrences(of: ";", with: "\\;")
                .components(separatedBy: .newlines).joined(separator: "\\n")
        }
        func name(_ value: String) -> String {
            value.filter { $0 != "\"" && !$0.isNewline }
        }
        let host = InvitationAddress(organizer)
        guard InvitationAddress.valid(host.email),
              attendees.allSatisfy({ InvitationAddress.valid(InvitationAddress($0).email) }) else { return Data() }
        var lines = [
            "BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//Techopolis//Perspective Meetings//EN", "METHOD:REQUEST",
            "BEGIN:VEVENT", "UID:\(event.id)-\(Int(event.start.timeIntervalSince1970))@perspective",
            "SEQUENCE:0", "STATUS:CONFIRMED", "DTSTAMP:" + format.string(from: Date()),
            "DTSTART:" + format.string(from: event.start), "DTEND:" + format.string(from: event.end),
            "SUMMARY:" + text(event.title),
            "ORGANIZER" + (host.name.isEmpty ? "" : ";CN=\"\(name(host.name))\"") + ":mailto:" + host.email,
        ]
        for attendee in attendees.map(InvitationAddress.init) where attendee.email.caseInsensitiveCompare(host.email) != .orderedSame {
            lines.append("ATTENDEE" + (attendee.name.isEmpty ? "" : ";CN=\"\(name(attendee.name))\"")
                + ";ROLE=REQ-PARTICIPANT;PARTSTAT=NEEDS-ACTION;RSVP=TRUE:mailto:" + attendee.email)
        }
        if !event.link.isEmpty && event.link.rangeOfCharacter(from: .newlines) == nil {
            lines.append("URL:" + event.link)
            lines.append("LOCATION:" + text(event.link))
            lines.append("DESCRIPTION:" + text("Join: " + event.link))
        }
        return Data((lines + ["END:VEVENT", "END:VCALENDAR", ""]).map(fold).joined(separator: "\r\n").utf8)
    }

    static func decode(_ data: Data) throws -> Schedule {
        guard data.count <= 1_000_000, let text = String(data: data, encoding: .utf8) else {
            throw Failure.unsupported
        }
        let lines = text.replacingOccurrences(of: "\r\n", with: "\n")
            .replacingOccurrences(of: "\n ", with: "").replacingOccurrences(of: "\n\t", with: "")
            .split(separator: "\n")
        guard lines.first == "BEGIN:VCALENDAR", lines.last == "END:VCALENDAR" else { throw Failure.unsupported }
        var zones = [String: TimeZone]()
        var fields = [String: String]()
        var headers = Set<String>()
        var inside = false
        var finished = false
        for line in lines {
            if line == "BEGIN:VEVENT" && !inside && !finished {
                inside = true
                continue
            }
            if line == "END:VEVENT" && inside {
                inside = false
                finished = true
                continue
            }
            if line == "BEGIN:VCALENDAR" || line == "END:VCALENDAR" { continue }
            let pair = line.split(separator: ":", maxSplits: 1, omittingEmptySubsequences: false)
            guard pair.count == 2 else { throw Failure.unsupported }
            let parameters = pair[0].split(separator: ";")
            guard let base = parameters.first else { throw Failure.unsupported }
            let key = base.uppercased()
            if !inside {
                guard !finished, parameters.count == 1, headers.insert(key).inserted else {
                    throw Failure.unsupported
                }
                switch key {
                case "VERSION" where pair[1] == "2.0", "PRODID": break
                case "METHOD" where pair[1].uppercased() == "PUBLISH": break
                case "CALSCALE" where pair[1].uppercased() == "GREGORIAN": break
                default: throw Failure.unsupported
                }
                continue
            }
            if parameters.count > 1 {
                guard inside, parameters.count == 2, key == "DTSTART" || key == "DTEND",
                    parameters[1].hasPrefix("TZID="),
                    let zone = TimeZone(identifier: String(parameters[1].dropFirst(5)))
                else {
                    throw Failure.unsupported
                }
                zones[key] = zone
            }
            guard
                [
                    "SUMMARY", "DTSTART", "DTEND", "URL", "UID", "DTSTAMP", "DESCRIPTION",
                    "LOCATION", "RRULE", "STATUS", "SEQUENCE", "TRANSP", "CREATED", "LAST-MODIFIED",
                ].contains(key),
                fields[key] == nil
            else { throw Failure.unsupported }
            if inside { fields[key] = String(pair[1]) }
        }
        let format = formatter()
        guard finished, fields["STATUS"]?.uppercased() != "CANCELLED", let title = fields["SUMMARY"],
            zones["DTSTART"] == zones["DTEND"]
        else { throw Failure.unsupported }
        if let zone = zones["DTSTART"] {
            format.timeZone = zone
            format.dateFormat = "yyyyMMdd'T'HHmmss"
        }
        guard let first = fields["DTSTART"], let last = fields["DTEND"],
            let start = format.date(from: first), let end = format.date(from: last), end > start,
            format.string(from: start) == first, format.string(from: end) == last
        else { throw Failure.unsupported }
        var escaped = false
        var name = ""
        for character in title {
            if escaped {
                name.append(character == "n" ? "\n" : character)
                escaped = false
            } else if character == "\\" {
                escaped = true
            } else {
                name.append(character)
            }
        }
        var event = Schedule(
            title: name, link: fields["URL"] ?? "", start: start, end: end,
            zone: zones["DTSTART"]?.identifier ?? "UTC")
        if let rule = fields["RRULE"] {
            var components = [String: String]()
            for part in rule.uppercased().split(separator: ";") {
                let keyValue = part.split(separator: "=")
                guard keyValue.count == 2, ["FREQ", "INTERVAL", "COUNT"].contains(String(keyValue[0])),
                    components.updateValue(String(keyValue[1]), forKey: String(keyValue[0])) == nil
                else { throw Failure.unsupported }
            }
            guard let count = Int(components["COUNT"] ?? ""), let interval = Int(components["INTERVAL"] ?? "1")
            else { throw Failure.unsupported }
            switch components["FREQ"] {
            case "DAILY": event.frequency = .daily
            case "WEEKLY": event.frequency = .weekly
            default: throw Failure.unsupported
            }
            event.count = count
            event.repeatInterval = interval
        }
        guard event.valid else { throw Failure.unsupported }
        return event
    }
}

/// An address typed as "name@example.com" or "Name <name@example.com>".
struct InvitationAddress: Equatable {
    let name: String
    let email: String
    init(_ value: String) {
        let trimmed = value.trimmingCharacters(in: .whitespacesAndNewlines)
        if let open = trimmed.lastIndex(of: "<"), trimmed.hasSuffix(">") {
            name = trimmed[..<open].trimmingCharacters(in: .whitespaces)
            email = String(trimmed[trimmed.index(after: open)..<trimmed.index(before: trimmed.endIndex)])
        } else {
            name = ""
            email = trimmed
        }
    }
    static func valid(_ value: String) -> Bool {
        let pieces = value.split(separator: "@", omittingEmptySubsequences: false)
        return pieces.count == 2 && pieces.allSatisfy { !$0.isEmpty }
            && value.utf8.count <= 254
            && value.rangeOfCharacter(from: .controlCharacters) == nil
            && !value.contains { $0.isWhitespace || ",;<>\"?&#:\\".contains($0) }
            && value.range(of: "%[0-9a-fA-F]{2}", options: .regularExpression) == nil
    }
}
