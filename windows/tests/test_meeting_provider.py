import pytest

from perspective_meetings.meeting_provider import detect_meeting_provider


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("https://zoom.us/j/123", "Zoom"),
        ("https://us02web.zoom.us/j/123", "Zoom"),
        ("https://ZOOM.COM./j/123", "Zoom"),
        ("zoommtg://zoom.us/join?action=join", "Zoom"),
        ("zoomus://zoom.us/room", "Zoom"),
        ("https://teams.microsoft.com/l/meetup-join/123", "Microsoft Teams"),
        ("https://teams.live.com/meet/123", "Microsoft Teams"),
        ("https://teams.microsoft.us/meeting", "Microsoft Teams"),
        ("https://teams.cloud.microsoft/meeting", "Microsoft Teams"),
        ("msteams://teams.microsoft.com/l/meetup-join/123", "Microsoft Teams"),
        ("https://meet.google.com/abc-defg-hij", "Google Meet"),
        ("https://www.meet.google.com/abc-defg-hij", "Google Meet"),
        ("https://company.webex.com/meet/person", "Webex"),
        ("https://webex.com/meet/person", "Webex"),
        ("webex://company.webex.com/meet/person", "Webex"),
        ("wbx://company.webex.com/meet/person", "Webex"),
        ("https://facetime.apple.com/join#token", "FaceTime"),
        ("facetime:person@example.org", "FaceTime"),
        ("facetime-audio://person@example.org", "FaceTime"),
        ("https://whereby.com/example", "Other"),
        ("https://gotomeeting.com/join/123", "GoTo Meeting"),
        ("https://global.gotomeeting.com/join/123", "GoTo Meeting"),
        ("https://meet.goto.com/123", "GoTo Meeting"),
        ("https://meet.jit.si/example", "Jitsi Meet"),
        ("https://regional.meet.jit.si/example", "Jitsi Meet"),
        ("https://bluejeans.com/123", "BlueJeans"),
        ("https://company.bluejeans.com/123", "BlueJeans"),
        ("https://goto.com/", "Other"),
        ("https://jitsi.org/", "Other"),
        ("https://jitsi.example.org/example", "Other"),
        ("https://gotomeeting.com.evil.example/join/123", "Other"),
        ("https://notgotomeeting.com/join/123", "Other"),
        ("https://meet.goto.com.evil.example/123", "Other"),
        ("https://notmeet.goto.com/123", "Other"),
        ("https://meet.jit.si.evil.example/example", "Other"),
        ("https://notmeet.jit.si/example", "Other"),
        ("https://bluejeans.com.evil.example/123", "Other"),
        ("https://notbluejeans.com/123", "Other"),
        ("https://bluejeans.com@evil.example/123", "Other"),
        ("msteams://meet.goto.com/123", "Other"),
        ("https://discord.com/channels/1/2", "Other"),
        ("https://example.org/zoom.us", "Other"),
        ("https://zoom.us.evil.example/j/123", "Other"),
        ("https://notzoom.us/j/123", "Other"),
        ("https://teams.microsoft.com.evil.example/", "Other"),
        ("https://meet-google.com/", "Other"),
        ("https://evilwebex.com/", "Other"),
        ("https://facetime.apple.com.evil.example/", "Other"),
        ("https://zoom.us@evil.example/j/123", "Other"),
        ("zoommtg://zoom.us.evil.example/join", "Other"),
        ("msteams://zoom.us/meeting", "Other"),
        ("https://bad..zoom.us/", "Other"),
        ("https://-bad.zoom.us/", "Other"),
    ],
)
def test_provider_detection(url, expected):
    assert detect_meeting_provider(url) == expected


@pytest.mark.parametrize(
    "url",
    [
        None, 42, b"https://zoom.us/", "", "not a url", "javascript:alert(1)",
        "https://", "zoommtg:join", "facetime:", "facetime-audio:?call=yes",
        "https://zoom.us:invalid/", "https://[broken", "https://zoom.us/\nroom",
        "https://zoom.us:99999/", "https://exa mple.zoom.us/",
    ],
)
def test_invalid_inputs_are_other(url):
    assert detect_meeting_provider(url) == "Other"


@pytest.mark.parametrize(
    ("host", "expected"),
    [
        ("Us02Web.Zoom.US", "Zoom"),
        ("global.gotomeeting.com", "GoTo Meeting"),
        ("meet.goto.com", "GoTo Meeting"),
        ("meet.jit.si", "Jitsi Meet"),
        ("bluejeans.com", "BlueJeans"),
    ],
)
def test_complete_link_is_not_changed(host, expected):
    url = f"  https://{host}/j/123?pwd=a%2Bb&next=%2Fmeet%3Fx%3D1&pwd=two#join  "
    original = url
    assert detect_meeting_provider(url) == expected
    assert url == original
