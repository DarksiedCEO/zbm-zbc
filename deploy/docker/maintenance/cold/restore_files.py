"""The names of what a restore writes beside a store, and the one question of an ordinary start. It imports nothing: the launcher asks it before anything else is there."""
INTENT='member-restore-intent.json';COMPLETE='member-restore-complete.json';OWNER='member-restore-owner.json';AWAY='member-restore-away.json';SCRATCH='member-restore-scratch'
def unfinished(root):
 """Not a store: a restore was cut off here, or is being put away. No ordinary service starts on it."""
 control=root/'control';there=lambda n:(control/n).exists() or (control/n).is_symlink()
 return there(AWAY) or there(INTENT) and not there(COMPLETE)
