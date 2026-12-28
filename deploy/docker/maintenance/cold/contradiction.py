"""A contradiction: a proof that says something else than it must. It is marked where the two are compared, never recognized by a text. It alone locks a
recovery for good; everything else that stops one (no answer, a time limit, a failed write, an ended program) may be tried again."""
def contradicts(exc,*fixed):
 """fixed: the fields of the request that are real, by the word of whoever keeps the thing: no other request leads round them. Without them it may be a slip of the pen."""
 exc.contradiction=True;exc.fixed=fixed;return exc
def marked(exc):return getattr(exc,'contradiction',False)is True
