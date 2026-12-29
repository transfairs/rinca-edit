"""qtedit's git tools for one window: blame, branches and merge
conflicts (git, through vcs.py).

Komodo IDE has none of them; they follow Komodo's items in File >
Source Code Control and in the editor's Source Code Control menu
(scc_ui/controller.py has the menus and Komodo's commands, whose Show
Changes replaced the git-only Diff that was here).
"""
import os

from PySide6.QtCore import QObject
from PySide6.QtWidgets import QMessageBox

from qtedit import conflicts, merge_conflicts, vcs
from qtedit.blame import Blame
from qtedit.inline_blame import PREF as INLINE_BLAME_PREF
from qtedit.inline_blame import InlineBlame
from qtedit.menus import Command
from qtedit.scc_dialogs import BranchesDialog, ConflictWindow


class SourceControl(QObject):
    def __init__(self, window):
        super().__init__(window)
        self.window = window
        self._conflict_windows = {}  # path -> ConflictWindow
        self.inline_blame = InlineBlame(window, lambda: bool(self._prefs().get(INLINE_BLAME_PREF, False)))

    @staticmethod
    def _prefs():
        from qtedit.prefs import get_global_prefs
        return get_global_prefs()

    def editor_changed(self, editor):
        """The current view changed: its inline blame and conflict marks."""
        self.inline_blame.set_editor(editor)
        if editor is not None and hasattr(editor, "current_text"):
            merge_conflicts.marks_for(editor)

    def file_loaded(self, editor):
        """A file was opened or reloaded: mark its conflicts."""
        marks = merge_conflicts.marks_for(editor)
        if marks is not None:
            marks.update()

    # Where things are ------------------------------------------------------------------

    def _file(self):
        editor = self.window._editor()
        path = getattr(editor, "filepath", None) if editor is not None else None
        return editor, path

    def root(self):
        """The repository of the current file, else of the project."""
        _editor, path = self._file()
        if path:
            root = vcs.repo_root(path)
            if root:
                return root
        project_dir = self.window.current_project_dir()
        if project_dir:
            return vcs.repo_root(project_dir)
        return None

    def _file_in_repo(self):
        _editor, path = self._file()
        return bool(path) and vcs.repo_root(path) is not None

    # Commands ---------------------------------------------------------------------------

    def commands(self):
        return {
            "cmd_SCCblame": Command(self.toggle_blame, enabled=self._file_in_repo,
                                    checked=self.blame_shown),
            "cmd_SCCbranches": Command(self.branches, enabled=lambda: self.root() is not None),
            "cmd_SCCresolveConflicts": Command(self.resolve_conflicts, enabled=self._has_conflicts),
            "cmd_SCCmergeAbort": Command(self.abort_merge, enabled=self._merging),
            "cmd_SCCinlineBlame": Command(self.toggle_inline_blame,
                                          checked=lambda: bool(self._prefs().get(INLINE_BLAME_PREF, False))),
            "cmd_conflictAcceptCurrent": Command(lambda: self.accept(conflicts.OURS), enabled=self._in_conflict),
            "cmd_conflictAcceptIncoming": Command(lambda: self.accept(conflicts.THEIRS), enabled=self._in_conflict),
            "cmd_conflictAcceptBoth": Command(lambda: self.accept(conflicts.OURS_THEN_THEIRS),
                                              enabled=self._in_conflict),
            "cmd_conflictAcceptBase": Command(lambda: self.accept(merge_conflicts.BASE),
                                              enabled=lambda: self._in_conflict(with_base=True)),
            "cmd_conflictNext": Command(lambda: self.go_to_conflict(1), enabled=self._has_blocks),
            "cmd_conflictPrevious": Command(lambda: self.go_to_conflict(-1), enabled=self._has_blocks),
            "cmd_conflictMarkResolved": Command(self.mark_resolved, enabled=self._can_mark_resolved),
        }

    # Inline blame and conflicts in the editor (inline_blame.py, merge_conflicts.py) ----

    def toggle_inline_blame(self):
        prefs = self._prefs()
        prefs.set(INLINE_BLAME_PREF, not prefs.get(INLINE_BLAME_PREF, False))
        self.inline_blame.refresh()

    def _code_editor(self):
        editor = self.window._editor()
        return editor if editor is not None and hasattr(editor, "current_text") else None

    def _in_conflict(self, with_base=False):
        editor = self._code_editor()
        block = merge_conflicts.block_at(editor) if editor is not None else None
        return block is not None and (not with_base or block.base is not None)

    def _has_blocks(self):
        editor = self._code_editor()
        return editor is not None and conflicts.has_conflicts(editor.current_text())

    def accept(self, choice):
        editor = self._code_editor()
        block = merge_conflicts.block_at(editor) if editor is not None else None
        if block is None:
            return False
        merge_conflicts.resolve(editor, block, choice)
        marks = merge_conflicts.marks_for(editor, create=False)
        if marks is not None:
            marks.update()
        if not conflicts.has_conflicts(editor.current_text()):
            self.window.status_bar.showMessage(
                "No conflicts left in this file: save it, then Mark as Resolved (git add).", 8000)
        return True

    def go_to_conflict(self, direction):
        editor = self._code_editor()
        line = merge_conflicts.next_block(editor, direction) if editor is not None else None
        if line is None:
            return False
        editor.gotoLine(line)
        editor.scrollCaret()
        return True

    def _conflicted_rel(self):
        editor, path = self._file()
        if not path or editor is None or not hasattr(editor, "current_text"):
            return None, None
        root = vcs.repo_root(path)
        if root is None:
            return None, None
        rel = vcs.relative_path(root, path)
        return (root, rel) if rel in vcs.conflicted_files(root) else (None, None)

    def _can_mark_resolved(self):
        editor = self._code_editor()
        if editor is None or editor.modify() or conflicts.has_conflicts(editor.current_text()):
            return False
        return self._conflicted_rel()[0] is not None

    def mark_resolved(self):
        root, rel = self._conflicted_rel()
        if root is None:
            return False
        ok, message = vcs.git_mark_resolved(root, rel)
        if not ok:
            self.window.status_bar.showMessage(f"git add failed: {message}", 8000)
            return False
        self.window.status_bar.showMessage(f"{rel} is resolved.", 5000)
        self.work_tree_changed()
        return True

    def _has_conflicts(self):
        root = self.root()
        return root is not None and bool(vcs.conflicted_files(root))

    def _merging(self):
        root = self.root()
        return root is not None and vcs.merge_in_progress(root)

    # Blame ----------------------------------------------------------------------------

    def blame_of(self, editor):
        return getattr(editor, "_scc_blame", None)

    def blame_shown(self):
        editor, _path = self._file()
        return editor is not None and self.blame_of(editor) is not None

    def toggle_blame(self):
        editor, path = self._file()
        if editor is None:
            return
        blame = self.blame_of(editor)
        if blame is not None:
            blame.stop()
            editor._scc_blame = None
            return
        root = vcs.repo_root(path) if path else None
        if root is None:
            return
        blame = Blame(editor, root, path)
        blame.commitRequested.connect(lambda commit, r=root: self.show_commit(r, commit))
        blame.failed.connect(lambda message: self.window.status_bar.showMessage(
            f"Blame: {message.splitlines()[0] if message else 'git failed'}", 6000))
        editor._scc_blame = blame
        return blame

    def show_commit(self, root, commit):
        self.window.show_diff_window(vcs.git_show(root, commit), f"Commit {commit[:8]}", cwd=root)

    def refresh_blames(self):
        """After a commit or a checkout: blame every blamed buffer again."""
        for editor in self.window._all_code_editors():
            blame = self.blame_of(editor)
            if blame is not None:
                blame.refresh()

    # Branches -------------------------------------------------------------------------

    def branches(self, root=None):
        root = root or self.root()
        if root is None:
            return None
        dialog = BranchesDialog(root, self.window)
        dialog.changed.connect(self.work_tree_changed)
        dialog.conflictsFound.connect(lambda paths, r=root: self._merge_conflicts(r, paths))
        dialog.setModal(True)
        dialog.show()
        return dialog

    def work_tree_changed(self):
        """Files may have changed on disk (checkout, merge, abort)."""
        self.window.check_disk_files()
        for editor in self.window._all_code_editors():
            self.file_loaded(editor)
        root = self.root()
        if root:
            self.window.scc_ui().status_changed([root])
        self.refresh_blames()

    def _merge_conflicts(self, root, paths):
        answer = QMessageBox.question(
            self.window, "Merge",
            f"The merge stopped with conflicts in {len(paths)} file(s):\n\n"
            + "\n".join(paths[:10]) + ("\n..." if len(paths) > 10 else "")
            + "\n\nResolve the first one now?")
        if answer == QMessageBox.StandardButton.Yes:
            self.open_conflict(root, paths[0])

    # Conflicts ------------------------------------------------------------------------

    def resolve_conflicts(self):
        root = self.root()
        if root is None:
            return None
        conflicted = vcs.conflicted_files(root)
        if not conflicted:
            return None
        _editor, path = self._file()
        rel = vcs.relative_path(root, path) if path else None
        return self.open_conflict(root, rel if rel in conflicted else conflicted[0])

    def open_conflict(self, root, rel_path):
        path = os.path.join(root, *rel_path.split("/"))
        window = self._conflict_windows.get(path)
        if window is not None:
            window.raise_()
            window.activateWindow()
            return window
        editor = self._editor_for(path)
        if editor is not None and editor.modify():
            QMessageBox.information(
                self.window, "Resolve Conflicts",
                f"{rel_path} has unsaved changes in the editor. Save or revert them first.")
            return None
        window = ConflictWindow(root, rel_path, self.window)
        window.resolved.connect(lambda _p: self.work_tree_changed())
        window.finished.connect(lambda _r, p=path: self._conflict_windows.pop(p, None))
        self._conflict_windows[path] = window
        window.show()
        return window

    def _editor_for(self, path):
        for editor in self.window._all_code_editors():
            if getattr(editor, "filepath", None) and os.path.realpath(editor.filepath) == os.path.realpath(path):
                return editor
        return None

    def abort_merge(self, root=None):
        root = root or self.root()
        if root is None:
            return
        answer = QMessageBox.question(
            self.window, "Abort Merge",
            "Abort the merge? Changes made while resolving conflicts are lost.")
        if answer != QMessageBox.StandardButton.Yes:
            return
        ok, output = vcs.git_merge_abort(root)
        if not ok:
            QMessageBox.warning(self.window, "Abort Merge", output)
        self.work_tree_changed()
