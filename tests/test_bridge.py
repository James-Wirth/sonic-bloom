import unittest
from unittest.mock import MagicMock, Mock, patch

from Foundation import NSArray, NSDate, NSNull

from sonic_bloom.bridge.scripting_bridge import MusicApp, MusicAppError, _f
from sonic_bloom.tools.music_search import search_and_play


def track(pid: str) -> Mock:
    result = Mock()
    result.persistentID.return_value = pid
    result.name.return_value = f"Title {pid}"
    result.artist.return_value = "Artist"
    result.album.return_value = "Album"
    result.duration.return_value = 180
    return result


class BridgeTests(unittest.TestCase):
    def setUp(self):
        with patch("ScriptingBridge.SBApplication"):
            self.music = MusicApp()
        self.app = self.music._app
        self.app.isRunning.return_value = True
        self.app.playerState.return_value = _f("kPSP")
        self.library = MagicMock()
        self.app.sources.return_value = [Mock()]
        self.app.sources()[0].libraryPlaylists.return_value = [self.library]
        self.sleep = self.enterContext(patch("sonic_bloom.bridge.scripting_bridge.time.sleep"))

    def test_search_and_play_reuses_native_result(self):
        song = track("001")
        self.library.searchFor_only_.return_value = [song]
        self.app.currentTrack.return_value = song
        with patch("sonic_bloom.tools.music_search.get_music", return_value=self.music):
            result = search_and_play("title")
        self.assertEqual(result["track"]["name"], "Title 001")
        self.library.tracks.assert_not_called()
        song.playOnce_.assert_called_once_with(False)
        self.sleep.assert_not_called()
        song.albumArtist.assert_not_called()
        song.loved.assert_not_called()

    def test_stale_search_reference_uses_verified_bulk_match(self):
        stale, correct = track("002"), track("002")
        self.library.searchFor_only_.return_value = [stale]
        self.music.search_library("title")
        stale.persistentID.return_value = "003"
        tracks = self.library.tracks.return_value
        tracks.__len__.return_value = 10000
        ids = [str(i) for i in range(9999)] + ["002"]
        tracks.arrayByApplyingSelector_.return_value = NSArray.arrayWithArray_(ids)
        tracks.__getitem__.return_value = correct
        self.app.currentTrack.return_value = correct
        self.music.play_track("002")
        stale.playOnce_.assert_not_called()
        correct.playOnce_.assert_called_once_with(False)
        tracks.arrayByApplyingSelector_.assert_called_once_with(b"persistentID")
        tracks.__getitem__.assert_called_once_with(9999)
        tracks.__iter__.assert_not_called()

    def test_bulk_lookup_falls_back_when_order_changes(self):
        wrong, correct = track("1"), track("2")
        tracks = self.library.tracks.return_value
        tracks.__len__.return_value = 2
        tracks.arrayByApplyingSelector_.return_value = ["2", "1"]
        tracks.__getitem__.return_value = wrong
        tracks.__iter__.return_value = iter([wrong, correct])
        self.assertIs(self.music._find_track("2"), correct)

    def test_legacy_lookup_and_missing_track(self):
        song = track("1")
        self.library.tracks.return_value = [song]
        self.assertIs(self.music._find_track("1"), song)
        with self.assertRaisesRegex(MusicAppError, "Track not found"):
            self.music.play_track("2")
        song.playOnce_.assert_not_called()

    def test_waits_for_actual_track_when_already_playing(self):
        song = track("2")
        self.library.tracks.return_value = [song]
        self.app.currentTrack.side_effect = [track("1"), song]
        self.music.play_track("2")
        self.sleep.assert_called_once()
        song.playOnce_.assert_called_once_with(False)

    def test_playback_timeout_is_bounded(self):
        self.library.tracks.return_value = [track("2")]
        self.app.playerState.return_value = _f("kPSS")
        with patch("time.monotonic", side_effect=[0, 0.1, 2.1]):
            with self.assertRaisesRegex(MusicAppError, "confirm playback"):
                self.music.play_track("2")
        self.sleep.assert_called_once()

    def test_playlist_lookup_uses_native_match_and_waits_for_requested_playlist(self):
        playlists = MagicMock()
        self.app.sources()[0].userPlaylists.return_value = playlists
        target = track("2")
        playlists.objectWithName_.return_value = target
        self.app.currentPlaylist.side_effect = [track("1"), target]
        self.music.play_playlist("Title 2")
        playlists.__iter__.assert_not_called()
        target.playOnce_.assert_called_once_with(False)
        self.sleep.assert_called_once()

    def test_incomplete_bulk_dates_use_original_sort(self):
        tracks = self.library.tracks.return_value
        tracks.__len__.return_value = 2
        tracks.arrayByApplyingSelector_.return_value = []
        unplayed = track("1")
        unplayed.playedDate.return_value = None
        tracks.sortedArrayUsingDescriptors_.return_value = [track("2"), unplayed]
        self.assertEqual([t.persistent_id for t in self.music.recently_played()], ["2"])

    def test_immediate_playpause_does_not_sleep(self):
        self.app.playerState.side_effect = [_f("kPSp"), _f("kPSP"), _f("kPSP")]
        self.assertEqual(self.music.playpause(), "playing")
        self.sleep.assert_not_called()

    def test_prepared_store_track_plays_without_waiting(self):
        with (
            patch("MediaPlayer.MPMusicPlayerController") as controller,
            patch("MediaPlayer.MPMusicPlayerStoreQueueDescriptor"),
            patch("Foundation.NSRunLoop") as run_loop,
        ):
            import MediaPlayer as MP
            player = controller.systemMusicPlayer.return_value
            player.playbackState.side_effect = [MP.MPMusicPlaybackStateStopped, MP.MPMusicPlaybackStatePlaying]
            player.isPreparedToPlay.return_value = True
            self.music.play_store_track("123")
            self.assertIs(self.music._stream_player, player)
            player.play.assert_called_once()
            run_loop.currentRunLoop.return_value.runMode_beforeDate_.assert_called_once()
            self.sleep.assert_not_called()

    def test_stats_use_playlist_duration_with_individual_fallback(self):
        tracks = [track("1"), track("2")]
        self.library.tracks.return_value = tracks
        self.library.duration.return_value = 360
        expected = {"track_count": 2, "total_hours": 0.1}
        self.assertEqual(self.music.get_library_stats(), expected)
        for song in tracks:
            song.duration.assert_not_called()
        self.library.duration.return_value = 0
        self.assertEqual(self.music.get_library_stats(), expected)
        for song in tracks:
            song.duration.assert_called_once()

    def test_recent_tracks_skip_unplayed_and_only_read_top_matches(self):
        tracks = self.library.tracks.return_value
        tracks.__len__.return_value = 4
        dates = [NSDate.dateWithTimeIntervalSince1970_(i) for i in (1, 3, 2)]
        tracks.arrayByApplyingSelector_.return_value = NSArray.arrayWithArray_([*dates, NSNull.null()])
        tracks.__getitem__.side_effect = lambda index: track(str(index))
        result = self.music.recently_played(limit=2)
        self.assertEqual([t.persistent_id for t in result], ["1", "2"])
        tracks.arrayByApplyingSelector_.assert_called_once_with(b"playedDate")
        self.assertEqual(tracks.__getitem__.call_count, 2)
        tracks.sortedArrayUsingDescriptors_.assert_not_called()

    def test_settings_do_not_load_track(self):
        self.app.soundVolume.return_value = 75
        self.assertEqual(self.music.player_state(include_track=False).volume, 75)
        self.app.currentTrack.assert_not_called()

    def test_recent_dates_preserve_ties_and_skip_unreadable_tracks(self):
        tracks = self.library.tracks.return_value
        old, new = [NSDate.dateWithTimeIntervalSince1970_(i) for i in (1, 2)]
        dates = NSArray.arrayWithArray_([old, NSNull.null(), new, new, new])
        tracks.__len__.return_value = len(dates)
        tracks.arrayByApplyingSelector_.return_value = dates
        songs = [track(str(i)) for i in range(len(dates))]
        songs[2].name.side_effect = RuntimeError("unreadable")
        tracks.__getitem__.side_effect = songs.__getitem__
        for limit, expected in [(2, ["3", "4"]), (100, ["3", "4", "0"])]:
            with self.subTest(limit=limit):
                result = self.music.recently_played(limit)
                self.assertEqual([t.persistent_id for t in result], expected)
        songs[1].name.assert_not_called()

    def test_stats_use_bulk_durations_before_individual_reads(self):
        self.library.duration.return_value = 0
        tracks = self.library.tracks.return_value
        tracks.__len__.return_value = 3
        tracks.arrayByApplyingSelector_.return_value = NSArray.arrayWithArray_([180, NSNull.null(), 180])
        self.assertEqual(self.music.get_library_stats(), {"track_count": 3, "total_hours": 0.1})
        tracks.arrayByApplyingSelector_.assert_called_once_with(b"duration")
        tracks.__iter__.assert_not_called()

    def test_playlist_listing_skips_unused_ids_and_preserves_names(self):
        playlist = track("1")
        playlist.name.return_value = "Jazz [live]"
        playlist.tracks.return_value = [track("2")]
        self.app.sources()[0].userPlaylists.return_value = [playlist]
        self.assertEqual(self.music.list_playlists(), [{"name": "Jazz [live]", "track_count": 1}])
        playlist.persistentID.assert_not_called()
