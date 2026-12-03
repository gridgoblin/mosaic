"""Delete moves videos to the Deleted list; its Delete button moves their files to the
trash. Here the trash is a fake that only removes copies made in the test's folder, and
the confirmation is answered without a window."""

import os
import shutil

import pytest
from PySide6.QtCore import Qt

import mosaic.player
from mosaic.player import delete_message
from mosaic.testing import click, landed, press, wait


def names(widget):
    return [widget.item(i).text() for i in range(widget.count())]


def select(widget, *texts):
    """Clicks the first item, as a user would (the list clicked last gets Delete), then
    selects the others too."""
    items = [widget.findItems(text, Qt.MatchExactly)[0] for text in texts]
    click(widget.viewport(), widget.visualItemRect(items[0]).center())
    for item in items[1:]:
        item.setSelected(True)


@pytest.fixture
def copies(player, video, tmp_path, monkeypatch):
    """a.mp4, b.mp4 and c.mp4 after the test video in the playlist, and the trash, the
    confirmation and the warning replaced: nothing outside tmp_path can be deleted."""
    paths = [str(tmp_path / name) for name in ("a.mp4", "b.mp4", "c.mp4")]
    for path in paths:
        shutil.copy(video, path)
    trash = {"moved": [], "fail": set(), "asked": [], "answer": True, "reported": []}

    def fake_trash(path):
        if os.path.dirname(path) != str(tmp_path) or path in trash["fail"]:
            return False  # never a file the test didn't make
        os.remove(path)
        trash["moved"].append(path)
        return True

    def fake_confirm(parent, paths):
        trash["asked"].append(list(paths))
        return trash["answer"]

    monkeypatch.setattr(mosaic.player, "move_to_trash", fake_trash)
    monkeypatch.setattr(mosaic.player, "confirm_delete", fake_confirm)
    monkeypatch.setattr(mosaic.player, "report_not_deleted", lambda parent, paths: trash["reported"].append(paths))
    player.add_videos(paths)
    yield paths, trash
    player.restore(player.deleted_items())
    while player.playlist.count() > 1:
        player.playlist.takeItem(1)
    if player.current is not player.playlist.item(0):
        player.open_item(player.playlist.item(0))
    landed(player)


@pytest.mark.gui
def test_delete_moves_the_selected_videos_to_the_deleted_list(player, copies):
    paths, trash = copies
    assert player.deleted_section.isHidden()
    select(player.playlist, "a.mp4", "c.mp4")
    assert player.last_list is player.playlist
    press(Qt.Key_Delete, Qt.ControlModifier)
    assert names(player.playlist) == ["test.mp4", "b.mp4"]
    assert names(player.deleted) == ["a.mp4", "c.mp4"]
    assert not player.deleted_section.isHidden() and "(2)" in player.deleted_title.text()
    assert all(os.path.exists(path) for path in paths)  # nothing deleted yet
    assert not trash["asked"]


@pytest.mark.gui
def test_delete_alone_only_takes_videos_out_of_the_playlist(player, copies):
    paths, trash = copies
    select(player.playlist, "b.mp4")
    press(Qt.Key_Delete)
    assert names(player.playlist) == ["test.mp4", "a.mp4", "c.mp4"]
    assert player.deleted.count() == 0 and player.deleted_section.isHidden()
    assert os.path.exists(paths[1]) and not trash["asked"]


@pytest.mark.gui
def test_restoring_puts_the_videos_back_where_they_were(player, copies):
    select(player.playlist, "a.mp4", "c.mp4")
    press(Qt.Key_Delete, Qt.ControlModifier)
    select(player.deleted, "a.mp4", "c.mp4")
    press(Qt.Key_Delete)  # the Deleted list was clicked last: Delete restores
    assert names(player.playlist) == ["test.mp4", "a.mp4", "b.mp4", "c.mp4"]
    assert player.deleted.count() == 0 and player.deleted_section.isHidden()

    # Moved one at a time, restored with the button, in any order.
    for name in ("a.mp4", "c.mp4", "b.mp4"):
        select(player.playlist, name)
        press(Qt.Key_Delete, Qt.ControlModifier)
    assert names(player.playlist) == ["test.mp4"]
    select(player.deleted, "c.mp4", "a.mp4")
    player.restore_selected()  # what the Restore button does
    assert names(player.playlist) == ["test.mp4", "a.mp4", "c.mp4"]
    select(player.deleted, "b.mp4")
    press(Qt.Key_Delete, Qt.ControlModifier)
    assert names(player.playlist) == ["test.mp4", "a.mp4", "b.mp4", "c.mp4"]


@pytest.mark.gui
def test_cancelling_the_confirmation_deletes_nothing(player, copies):
    paths, trash = copies
    select(player.playlist, "a.mp4")
    press(Qt.Key_Delete, Qt.ControlModifier)
    trash["answer"] = False
    click(player.delete_button)
    assert trash["asked"] == [[paths[0]]]
    assert not trash["moved"] and os.path.exists(paths[0])
    assert names(player.deleted) == ["a.mp4"]


@pytest.mark.gui
def test_confirming_moves_the_files_to_the_trash(player, copies):
    paths, trash = copies
    select(player.playlist, "a.mp4", "b.mp4")
    press(Qt.Key_Delete, Qt.ControlModifier)
    click(player.delete_button)
    assert trash["asked"] == [paths[:2]]
    assert trash["moved"] == paths[:2]
    assert sorted(os.listdir(os.path.dirname(paths[0]))) == ["c.mp4"]
    assert player.deleted.count() == 0 and player.deleted_section.isHidden()
    assert names(player.playlist) == ["test.mp4", "c.mp4"]
    assert player.current is player.playlist.item(0)  # still playing the test video


@pytest.mark.gui
def test_a_file_that_cant_be_deleted_stays_in_the_list(player, copies):
    paths, trash = copies
    trash["fail"].add(paths[1])
    select(player.playlist, "a.mp4", "b.mp4")
    press(Qt.Key_Delete, Qt.ControlModifier)
    click(player.delete_button)
    assert trash["moved"] == [paths[0]]
    assert trash["reported"] == [[paths[1]]]
    assert names(player.deleted) == ["b.mp4"] and not player.deleted_section.isHidden()
    assert os.path.exists(paths[1])


@pytest.mark.gui
def test_the_video_playing_plays_on_until_deleted_then_the_next_one(player, copies):
    paths, trash = copies
    player.open_item(player.playlist.item(1))  # a.mp4
    landed(player)
    playing = player.current
    select(player.playlist, "a.mp4")
    press(Qt.Key_Delete, Qt.ControlModifier)
    assert player.current is playing and player.chunk > 0  # not skipped
    click(player.delete_button)
    assert trash["moved"] == [paths[0]]
    assert player.current is not None and player.current.text() == "b.mp4"
    landed(player)


@pytest.mark.gui
def test_next_after_a_video_waiting_to_be_deleted(player, copies):
    player.open_item(player.playlist.item(2))  # b.mp4
    select(player.playlist, "b.mp4")
    press(Qt.Key_Delete, Qt.ControlModifier)
    press(Qt.Key_N)
    assert player.current.text() == "c.mp4"
    player.open_item(player.deleted.item(0))  # b.mp4 again, still waiting
    press(Qt.Key_P)
    assert player.current.text() == "a.mp4"
    landed(player)


@pytest.mark.gui
def test_deleting_every_video_shows_the_empty_window(player, copies):
    paths, trash = copies
    player.open_item(player.playlist.item(1))  # a.mp4
    for row in range(player.playlist.count()):
        player.playlist.item(row).setSelected(True)
    player.last_list = player.playlist
    press(Qt.Key_Delete, Qt.ControlModifier)
    assert player.playlist.count() == 0 and player.current.text() == "a.mp4"
    click(player.delete_button)
    # The test video isn't the test's to delete: the fake trash refuses it.
    assert trash["moved"] == paths and trash["reported"] == [[player.deleted.item(0).data(Qt.UserRole)]]
    assert player.current is None
    assert player.time_label.text() == "Add videos to the playlist"


def test_the_confirmation_lists_the_files_and_their_size(tmp_path):
    paths = []
    for n in range(20):
        path = tmp_path / f"video {n}.mkv"
        path.write_bytes(b"x" * 100_000)
        paths.append(str(path))
    text = delete_message(paths)
    assert text.startswith("Move these 20 files (2.0 MB) to the trash?")
    assert "video 0.mkv" in text and "video 14.mkv" in text and "video 15.mkv" not in text
    assert text.endswith("and 5 more")
    assert delete_message(paths[:1]).startswith("Move this file (100.0 KB) to the trash?")


@pytest.mark.gui
def test_next_and_previous_keep_playing_or_paused(player, copies):
    player.open_item(player.playlist.item(1))  # a.mp4, playing
    landed(player)
    player.set_playing(False)
    press(Qt.Key_N)
    landed(player)
    assert player.current.text() == "b.mp4" and not player.playing
    t = player.position()
    wait(0.5)
    assert player.position() == pytest.approx(t, abs=0.02)  # it really waits
    player.set_playing(True)
    press(Qt.Key_P)
    assert player.current.text() == "a.mp4" and player.playing
    landed(player)


@pytest.mark.gui
def test_several_videos_opened_at_once_wait_paused(player, copies):
    paths, _trash = copies
    for name in ("a.mp4", "b.mp4", "c.mp4"):
        select(player.playlist, name)
        press(Qt.Key_Delete)  # out of the playlist: to be added again
    player.show_nothing()
    player.add_videos(paths[:2])
    assert player.current.text() == "a.mp4" and not player.playing
    landed(player)
    player.show_nothing()
    player.add_videos(paths[2:])  # one alone: it plays
    assert player.current.text() == "c.mp4" and player.playing
    landed(player)
    player.add_videos(paths[:2])
