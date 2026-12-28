"""A contradiction: a proof that says something else than it must. It is marked where the two are compared, never recognized by a text. It alone locks a
recovery for good; everything else that stops one (no answer, a time limit, a failed write, an ended program) may be tried again."""
def contradicts(exc):exc.contradiction=True;return exc
def marked(exc):return getattr(exc,'contradiction',False)is True
