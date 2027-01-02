"""What a person is told to do. Each advice stands here once; the log, the mails, `recovery`, `repair inspect` and the refusals take it from here, and a test (test_one_advice.py) finds every other one and
lays the runbook against these.

A command of the coordinator to the observer may have at most 200 characters of [A-Za-z0-9 ,._-] (HELPS and what stands beside it); a mail may have more. %(who)s: the service."""
DO = 'what to do: '
CALL = 'call the coordinator of this project'
FIRST = 'contact the coordinator of this project first'
REOPEN = 'repair reopen'

# ---- would this service start again (log_reconcile)
VARIABLE = {'finance': 'FIN_RECONCILE_MODE', 'legal': 'LEGAL_RECONCILE_MODE', 'compliance': 'COMPLIANCE_RECONCILE_MODE'}
ASK_FIRST = 'ask-first-'  # the name of a list with more than one line of the service begins with it: one write that was cut off has at most one
VOID = 'was a volume of %(who)s put back since it last ran. If yes or unsure, approve nothing, ' + CALL + '. If no, see the runbook, would not start again'
OLDER = 'keep all volumes. 1. Put the right one of %(who)s back, deploy again, then repair reopen. 2. If it is gone for good, recover from the backup, runbook, an older volume'
BEHIND = 'was a volume of %(who)s put back. If yes, put the right one back. If no, set its RECONCILE_MODE to 1, deploy it, then repair reopen, runbook, would not start again'
ONCE_MORE = 'first deploy the coordinator again, then repair reopen, for a volume may only not have answered for a moment. If it says the same after that: '
IF_AGAIN = 'If it says the same after that, the log of this service cannot be read for good: put the right volume of it back, or if there is none, recover from the backup, what came after it is given up, runbook, an older volume. If that does not end open: ' + CALL + '.'
MEMORY_GONE = 'keep all volumes. Nobody can say which volume is the right one, so none helps. Recover from the backup, what came after it is given up, runbook, an older volume'
NO_BACKUP_YET = 'it stays shut. Delete nothing and keep all volumes, of %(who)s too. No complete backup was ever made, so contact the coordinator of this project'
PUT_BACK = 'Was a volume put back, that of the coordinator too? Then it cannot know what is missing: put back all from the same moment, or go the way of the recovery (runbook, an older volume).'
PUT_NO_VOLUME = 'Put no other volume in until then. If this mail comes again, the volume of the coordinator may be failing: contact the coordinator of this project'
IF_IT_COMES_AGAIN = 'Nothing is to be done now. If this mail comes again, the volume of the coordinator may be failing: contact the coordinator of this project'
IS_LACKING = 'the way out stands in the mail that says what stays shut. Until then delete nothing and keep all volumes'
IN_RECOVERY = 'did %(who)s or ledger get another volume since the restore. If yes or unsure, approve nothing, ' + CALL + '. If no, runbook, would not start again'
CANNOT_KNOW = 'The programs cannot know it: a write that was cut off and a volume that lacks the last thing look the same.'


def void(who, name=None, events=0, recovery=False):
    """The whole of it, for the log, the mail and repair inspect: the question first, then the one step for a clear no. name: of the list.
    recovery: a restore has filled the volume and nothing was opened since, so that a volume was put back is no question."""
    said = (IN_RECOVERY if recovery else VOID) % {'who': who} + '. ' + CANNOT_KNOW
    if name and name.startswith(ASK_FIRST):
        return said + ' This list is longer than one such write, which speaks for a volume that was put back.'
    return said + (f' If no: {VARIABLE.get(who, "its variable")} set to {name} voids exactly the {events} events that the log of {who} names (WOULD_VOID)' + (', ' + SAME_TRIGGER if recovery else '') if name else '')


# ---- words that no command ends (self_open, recovery_service)
HELPS = {
    'THIS_SERVICE_HOLDS_ITS_OWN_STORE_AND_IS_STARTED_IN_THE_WRONG_MODE': 'set the variable BACKUP_RECOVERY_MODE of %(who)s to 0 in Railway and deploy it again. Its store is there. No recovery, and no other volume',
    'A_CONTROL_FILE_OF_THIS_VOLUME_IS_MISSING_OR_UNREADABLE': FIRST + '. Delete nothing on the volume of %(who)s, and give it no other one',
    'THIS_SERVICE_WAITS_FOR_A_RESTORE_ON_AN_EMPTY_VOLUME': 'keep all old volumes, nothing is deleted. If the volume with the store is lost, a recovery is needed, see the runbook. The role recover needs a new empty volume of its own too',
    'THIS_RESTORED_STORE_IS_NOT_PROVED_THE_ROLE_RECOVER_AND_RECOVER_TRIGGER_COME_FIRST': 'the recovery is not over. In the place of the coordinator the role recover on the volume that it had, then the same recover-trigger',
    'THE_SERVICE_WAITS_FOR_AN_APPROVAL_OF_ITS_LIST_ITS_LOG_NAMES_IT': VOID,
    'THE_SERVICE_WOULD_NOT_START_AGAIN_ITS_LOG_NAMES_THE_LIST_TO_BE_APPROVED': VOID,
    'THE_LEDGER_HOLDS_A_LINE_THAT_THIS_SERVICE_HAS_NOT_IT_WOULD_NOT_START': BEHIND,
    'THE_VOLUME_OF_THE_SERVICE_IS_OLDER_THAN_THE_ONE_IT_LAST_WORKED_ON': OLDER,
    'THE_COORDINATOR_DOES_NOT_SAY_HOW_FAR_THIS_SERVICE_HAD_COME_REPAIR_REOPEN': REOPEN + '. Nothing was declared void. %(who)s could not ask whether its volume is older. If this comes again, ' + CALL,
    'ORIGINAL_STORE_MISSING_RESTORE_REQUIRED': FIRST + '. The store of %(who)s is not on its volume. Keep all volumes. The right volume or the full recovery brings it back',
    'MEMBER_SERVICE_TOKEN_MISSING': 'set the missing service token of %(who)s in Railway, deploy %(who)s again, then repair reopen',
    'OWNER_CAPACITY_POLICY_MISMATCH': 'give %(who)s the same BACKUP_CAPACITY_POLICY as the coordinator and deploy it again',
    'THE_DUE_IS_TOO_FAR_AHEAD': FIRST + '. BACKUP_FIRST_DUE_UTC_SECONDS of the observer or a clock is wrong',
    'THE_COORDINATOR_HAS_NO_ROOM_FOR_A_BACKUP_AND_ITS_WAY_BACK': FIRST + '. The volume of the coordinator is nearly full, and give no other command before',
    'THE_COORDINATOR_CANNOT_WRITE': FIRST + '. The volume of the coordinator is full or broken'}
NOT_READY = 'deploy %(who)s again, then repair reopen. If it does not start again, set its RECONCILE_MODE variable to 1, deploy it, then repair reopen, runbook, would not start again'  # the Ledger may have died in a write of it
EARLIER = 'keep all volumes. The recovery is over and the volume of %(who)s is older. Put back the one that it had then. If that is lost, contact the coordinator of this project'
HEARD = 'wait, it goes on by itself. Look in Railway whether the service that is named runs. Restart or replace nothing else, and give no command'
SAME_COMMIT = 'deploy %(who)s again, of the same commit as the others'
BOTH_AGAIN = 'deploy the observer and the coordinator again, of the same commit'
NOT_READ_HERE = BOTH_AGAIN + '. If it comes again, ' + CALL + '. The log of the coordinator has what it wanted to say'
NOT_UNDERSTOOD = CALL + '. What the coordinator advises could not be read here, its log has it. Give no command before'
AT_THE_LIMIT = 'At the limit a deployment or restart of any service shuts all five, and nothing opens them again.'
LARGE_LEDGER = FIRST + ', and deploy no service until then'
NEW_COORDINATOR = 'keep all volumes. 1. Put the volume of the coordinator that ran last back, deploy it, then repair reopen. 2. If it is gone, recover from the backup, what came after is lost, runbook, an older volume'
IF_NEITHER = 'If that does not end open: ' + CALL + '.'
VOLUMES = FIRST + '. Keep all volumes. Then the newer volume of %(who)s back, or all six of one moment, or the full recovery'
AGAIN = 'deploy %(who)s again'
AGAIN_AND_REOPEN = 'deploy %(who)s again, then repair reopen'
SESSION = 'end the open ssh session of %(who)s or deploy it again'

# ---- a recovery
NO_RECOVERY = 'no recovery can begin here. Keep all volumes there are. The role recover needs a new empty volume of its own too, beside those of the five. See the runbook, fresh-volume recovery'
NOTHING_OPENED = 'nothing was opened. '
OTHER_COPY = 'this copy proves nothing. take the catalog entry before it, it is in the mail BACKUP DONE of the day before, and six new empty volumes'
SEE_NAMED = NOTHING_OPENED + 'see %s. '
COPY_BEFORE = 'Take the copy before this one and six new empty volumes, runbook, fresh-volume recovery'
LOCKED = NOTHING_OPENED + OTHER_COPY + '. see the runbook, fresh-volume recovery'
SAME_TRIGGER = 'then the same recover-trigger again'
PUT_RIGHT = NOTHING_OPENED + 'put right%s what is named, then give the same recover-trigger again, or a corrected one for the same copy. tries so far %d'
TRIGGER = 'give recover-trigger. Do not deploy this role again after that'
IN_USE = 'nothing was changed. this is the volume of a coordinator in use. give this service the start command of the coordinator back and deploy it again. a recovery needs a new empty volume here too'
UNWRITTEN = NOTHING_OPENED + 'the volume of this role cannot be written. do not deploy it again before that, and see the runbook, fresh-volume recovery'
ACCEPT = NOTHING_OPENED + 'recovery report names each line. To open on exactly these give recover-trigger with accepted '

# ---- the money after it
CHECK = 'recovery check'
CHECK_MAKES_IT = 'recovery check makes it anew. What you had released or settled has to be said again'
REPORT_IS_GONE = 'the report of the recovery cannot be read, in none of its two copies. recovery check makes it anew'
ONE_COPY = 'one of the two copies of the report cannot be read, or Finance holds another list than the report says, so what is here may be older. All that is named is held, also what you had released or settled: say it again where it is still so, after recovery check has compared again'
MADE_ANEW = 'THE REPORT WAS MADE ANEW, for one of its two copies could not be read, or neither. What you had released or settled is not known any more: all that can be meant is held, and you say it again where it is still so. '
ASK_REPORT = 'recovery report says how it stands'
CHECK_AGAIN = '; recovery check again'
THEN_CHECK = ', then recovery check'
RIGHTS = 'Account, Balance, Balance transactions, Charges, Refunds, Disputes, Payouts, Checkout Sessions and PaymentIntents'  # what recovery_books reads; a test lays this against the code and the runbook
NEW_KEY = 'at Stripe make a restricted key of the same account and mode that may only read: ' + RIGHTS + '. Set it as BACKUP_RECOVERY_STRIPE_KEY of the coordinator and deploy the coordinator again'
GIVE_KEY = ('the coordinator needs both, the variable BACKUP_RECOVERY_STRIPE_KEY and the start command recover. Set what is missing, in any order, and deploy the coordinator again. '
            'If the key is lost, make a new restricted one at Stripe, see the runbook')
BOTH_NEEDED = 'BACKUP_RECOVERY_STRIPE_KEY and the start command recover are both needed here, in any order'  # a refusal arrives with 100 characters
TAKE_KEY = 'give this service the start command of the coordinator back, and take BACKUP_RECOVERY_STRIPE_KEY away from it'
DISAGREE = 'recovery report names each under disagree. An entry by hand whose event came later is taken back by a correction that reverses it. Then recovery check'
DIFFER = 'recovery report names each. Where something is in the books twice, take the entry by hand back by a correction that reverses it. Then recovery check'
ONCE = 'recovery check, then recovery report, which names each'
MISSING = 'recovery report names each and what to do about it. Then recovery check'
EACH_LINE = 'do what stands at each line under missing' + THEN_CHECK
YES = 'recovery check, and if it says the same: recovery yes '
YES_TO = 'recovery check, then recovery yes '
NO_YES = CALL + '. Then recovery check, and recovery yes with the digest that it names'
HELD_INVOICES = 'recovery report names each under pages, with its sum, its payment and what ends it. Do not order the same work anew meanwhile: the new invoice would be charged as well'
NO_PAGE_FOR_ANYBODY = 'NO PAYMENT PAGE IS MADE FOR ANY INVOICE as long as a payment stands for an invoice that Finance does not know, see pages. One invoice that is other work: recovery release INVOICE. '
CONTACT_FREE = 'write to each of them: nothing stands against a payment page any more, unless pages in the report names his invoice. Send him a new page. recovery report names them under asked, with client, sum and time'
WHO_ASKED = 'the list of who asked for a page and was told that we contact him could not be read. These are the clients whose invoices are held: one of them may be waiting for our word. recovery report names them under asked. Write to each of them'
CONTACT_THEM = 'write to each of them. recovery report names them under asked, with client, sum and time. One who is to pay after all: recovery release and his invoice, and send him a new page'
PAGES_ARE_OPEN = '%d pages from before the disaster can still be paid, see open_pages: close them in the Dashboard. '
CLOSE_THE_PAGE = 'its client has the address and can still pay. If his invoice was replaced by a lost one, he would pay twice: close it in the Dashboard, or it ends by itself at that time'
LOST_AND_HELD = HELD_INVOICES + '. If the same work was typed anew, that invoice is voided first; before_a_void in the report says how'
HELD_BY_NOBODY = CALL + '. The coordinator does not know the recovery from which this list is, so no comparison ends it'
# An invoice that nobody is asked to pay (recovery_books.pages)
WAYS = {
    'PAID_PAGE_UNKNOWN': 'it is paid at Stripe, or can still be, by a page that Finance does not know, so Finance books the money and leaves the invoice open',
    'PAID_INVOICE_UNKNOWN': 'it is paid at Stripe, or can still be, and Finance does not know the invoice',
    'PAID_AND_UNAPPLIED': 'it is paid, and Finance has booked the money to no invoice',
    'PAID_AND_OPEN_AGAIN': 'it was paid and given back, and Finance has opened it again, but the refund has not gone through: at Stripe the money is with us',
    'PAID_AND_SHOWN_OPEN': 'it is paid. Finance shows it as open because money for it was given back or disputed before, and does not see that what is here now pays it',
    'PAID_BY_HAND': 'it is paid by hand and still open in Finance, for an entry by hand settles no invoice: ask nobody for this money',
    'OPEN_PAGE_UNKNOWN': 'a page that Finance does not know is open at Stripe and can still be paid'}
ENDS_UNPAID = 'It ends by itself when the page has ended unpaid, a day after it was made at most'
ENDS_BY_A_FACT = 'It ends when Finance shows the invoice paid, or when all of the money is back with the client at Stripe; after that he can be asked anew. A void does not end it'
THE_LINE_FIRST = 'Something about this payment is not in the books yet: first do what its line under missing says, then recovery check. Give nothing back before that'
NOTHING_TO_DO = 'Nothing is to be done, and nothing is to be given back. Finance has no way to show it as paid again, so it stays here and no page is made for it'
BANK_FIRST = 'He has disputed this payment: give nothing back now, or he may get it twice. The bank decides'
WON = 'the money of a dispute that was won'
LOOK_AT_IT = ('the money of this invoice does not add up by itself: due %s, here by Stripe %s, by the bank %s, Finance shows it %s, open breaks of Finance on it: %s. Nobody is asked to pay it. Give nothing back and book nothing until the coordinator of '
              'this project has looked at it. When it is put right, or if it is right as it is: recovery release and its name')
HELD_BY_COMPLIANCE = 'held by Compliance: move nothing, and give nothing back. The break of Finance says to Andre what is to be done, and no word to recovery ends it'
IT_WAITS = 'this invoice waits: %s is not decided yet. Nobody is asked to pay it, and nothing is to be given back now. The bank or Stripe decides; then recovery check says what is left to be done'
IT_IS_NOT_DECIDED = 'more was paid for this invoice than is due, and Stripe has not decided all of it yet: give nothing back now. When it is decided, recovery check says what is left to be done'
ASK_COMPLIANCE = 'First look at the client at Compliance: GET /fin/v1/clients/%s/billing-readiness. If it does not say plainly that he may be billed, give nothing back. Then: '
ASK_WHOSE = 'First find out whose it is, and look at him at Compliance; without a clean answer give nothing back. Then: '
GIVE_IT_BACK_AGAIN = '. If its line under missing does not end it: %sgive the money back to him once more in the Stripe Dashboard (Payments, this payment, Refund)'
ENDS_BY_THE_MONEY = 'It ends when all of the money is back with the client at Stripe. Finance books the payment to no invoice when it arrives, and the number of this invoice is never used again'
IS_SETTLED = 'It is settled by your word: pages are made again, but not for its own invoice, nor for those under stay_held'
NO_PAGE_AT_ALL = 'Until then no payment page is made for any invoice, for nobody can know which one was made in its place. One that is surely other work: recovery release and its name. '
NUMBER_IS_GONE = 'This order number cannot be used any more: a payment page from before a disaster names its invoice, and our books do not have it. Nothing was made. Take a new number (request_id). If it is for the same work, first look under pages in recovery report: that work may be paid already'
SETTLED = 'If you know whose payment it is and that no invoice for its work will be charged: recovery settled %s. An invoice for the same work that was typed anew is voided before that, see before_a_void'
IS_IT_THE_SAME_WORK = 'if this invoice is for the same work as one of the payments under unexplained, do not go on: he would pay twice. If it is surely other work'
IS_ONE_OF_THESE_THE_SAME_WORK = 'you say: I know whose payment this is and for which work, and no invoice for this work will be charged. If one of the open invoices is the same work, void it before, or do not go on. A draft cannot be voided and cannot be paid: do not issue it. The open invoices that were made since the loss stay held, whoever they belong to, see stay_held. To go on'
NOT_ANEW = 'Do not order this work anew while this payment stands. If you did, the new invoice is charged as well: void it, see before_a_void in the report, and do not send its page'
NO_VOID = ('This invoice is held: a payment for it may be under way, or be here already, by a page that Finance does not know. A void would not stop that payment, and the same work would be charged twice. '
           'What ends it stands in recovery report under pages: the event of Stripe that books the payment, all of the money back with the client, or recovery settled if it is one of a lost invoice. ' + NOT_ANEW)
STAY_HELD = ('look at each. The same work as the payment: void it. Other work: recovery release and its name. Until then no page is made or shown for it. Finance refuses every void while a break stripe_unknown_session is open: before_a_void in the report says how to close it. One that ever had a page cannot be voided: leave it held, '
             'and close a page that is still open in the Stripe Dashboard, for it can be paid until it ends')
PAID_TWICE = 'this invoice was paid with other money too, so he has paid twice: give him back %d.%02d USD of %s in the Stripe Dashboard (Payments, this payment, Refund). When Finance has booked that, recovery check names the step that closes the break of Finance'
MONEY_OF_A_VOID = 'this invoice is void, and money of a payment for it is with us: it belongs to the client. Give him back %d.%02d USD of %s in the Stripe Dashboard (Payments, this payment, Refund), then recovery check'
PAID_TWICE_NOT_BOOKED = 'this invoice was paid with other money too, so he has paid twice, and this payment is not in the books yet. That comes first: do what its line under missing says. Then recovery check, and this line says how he gets it back'
PAYS_TWICE_SOON = 'this invoice is paid already, and this payment for it is still under way: he pays twice if it arrives. It cannot be given back before that. Tell him, and look here again'
THE_BANK_DECIDES = 'this invoice was paid with other money too, so he has paid twice, and he has disputed this payment: give nothing back now, or he may get it twice. The bank decides; wait. When the dispute has ended, recovery check says what is left to be done'
CLOSE_THE_BREAK = 'the money is back with him. Andre closes the break of Finance with his approval token: POST /fin/v1/breaks/%s/resolution with {"request_id":"close-%s","explanation_code":"misapplied_receipt","entry_id":"%s"}'
NOT_BOOKED_YET = 'the money is back with him, and Finance has not booked that yet' + ', then recovery check'
THEY_WAIT = '%d clients have asked for their page and were told that we contact them, see asked. '
SOMEBODY_MAY_WAIT = 'the list of who was told that we contact him could not be read, see the mail WHO WAITS FOR US. '
SEE_SURPLUS = 'recovery report names each under surplus, and what is to be done with it'
MAY_BE_THE_SAME_WORK = '%d open invoices may be for the same work as a payment that is settled, see stay_held: look at each. '
SOMEBODY_PAYS_TWICE = '%d payments are for an invoice that is paid already or void, see surplus: each says what is to be done. '
BEFORE_A_VOID = ('Finance refuses every void as long as a break stripe_unknown_session is open. Andre closes each of these first, with his approval token: POST /fin/v1/breaks/<name>/resolution with '
                 '{"request_id":"close-<name>","explanation_code":"unknown","evidence":[{"ref":"stripe-dashboard-2026-12-28","sha256":"' + '0123456789abcdef' * 4 + '"}]}. ref says where he has seen the payment, 1 to 128 of these: '
                 'letters, digits, full stop, underline, colon, hyphen, and no blank. sha256 is that of the page that he has kept of it, 64 of 0-9 and a-f. That moves no money. Then the void')
ARE_THE_NUMBERS_RIGHT = 'the money of this invoice does not add up by itself, see numbers. '
IF_THEY_ARE = 'If you do not know why, do not go on: ' + CALL + '. '
STAYS_AT_THE_DOOR = 'All that is due is here. Nobody is asked for it, also if Finance shows it open again: after this it is only named no more, until one of these numbers changes. If he has his money back in another way and is to pay after all, order the work anew under a new number. To go on'
HE_IS_ASKED = 'After this he can be asked for the whole sum of this invoice, %s, whatever is here of it, and it is named no more until one of these numbers changes. To go on'
NAMED_NO_MORE = 'After this it is named no more, until one of these numbers changes. To go on'
NOT_THE_SUM = CALL + '. recovery report names each under pages, with what is due, what is here by Stripe and by the bank, and the breaks of Finance. Until then give nothing back and book nothing for them'
TAKES_THE_RELEASE_BACK = 'after this no page is made or shown for this invoice. A page that is open at Stripe already can still be paid. To go on'
TAKES_THE_WORD_BACK = 'after this no payment page is made for any invoice again, but for those who are released after this. Who was released while this payment stood has to be released again. To go on'
TO_TAKE_IT_BACK = 'To take it back: recovery settled-undo and the payment, which recovery report names. Invoices that may be for the same work stay held by their names: recovery report, stay_held.'
THEN_WITH_DIGEST = 'read it, and then recovery %s %s %s'
THE_REST = 'the rest: recovery %s %s from-%d'
NOT_IN_FORCE_YET = 'it is written down here, but Finance has not answered, so it is not in force yet. It is sent again by itself: every few seconds, and if a backup copies, when that has ended. If it is about a payment, no page is made for any invoice until Finance has been read once more after that; by itself too. Give the same command again to see'
IN_FORCE = 'it is written down. No page is made for any invoice yet: the door opens as soon as Finance has been read once more, for something may have been ordered while you said it; that is held then too. It is done by itself within a minute. If this stands longer, money came meanwhile of which nobody can tell whose it is: recovery check, and after that it is in force'
ORDERED_SINCE = 'something moved in Finance since its log was read'
NOTHING_IS_LET_OUT = 'books and Stripe have to be compared at the moment of this word, and that could not be done: %s. This command has changed nothing, and everybody stays held as he was. '
MONEY_CAME = 'it is written down here, but money of this invoice moved in Finance while you said it, so it stays held. Give the same command again: it compares anew, and shows the new numbers'
FIRST_THE_SECOND_LOOK = 'a payment was just settled, and Finance is read once more before anything is released. It is done by itself; give it again in a minute'
SECOND_LOOK = 'a payment is settled, and no page is made for any invoice until Finance has been read once more: that is done by itself, every few seconds. '
COMPARES_ANEW = 'recovery check. It compares anew, and Finance then holds only what that comparison wants'
WAITS_FOR_THE_LOOK = 'It is done by itself, every few seconds, as soon as Finance answers and is open. Until then recovery settled-undo and the payment takes the word back, also now'
HELD_TOO = 'it is in force. The invoices under held_too were ordered while you said it, so they are held as well: look at each, as at those under stay_held'
HALF_WRITTEN = 'the volume of the coordinator has taken only one of the two copies, so this may be in force already. Give the same command again'
NOT_WRITTEN = 'the volume of the coordinator does not take it. This command has changed nothing. Give the same command again when it can write'
NOT_KNOWN = 'the volume of the coordinator failed while it was written, and cannot be read now. NOBODY KNOWS whether it was done: it may be in force already, or come into force. recovery report shows it as soon as the volume can be read; then give the same command again, or its undo'
IT_HAS_CHANGED = 'this command has changed nothing: what is shown has changed since. '
IT_STANDS = 'The same word that you gave before stands as it was. '
STANDS_UNCOMPARED = 'this word is written down here since you gave it before, and it stands; this command has changed nothing. Books and Stripe could not be compared now: %s. recovery report shows who is held. To have it compared: '
NOTHING_TO_TAKE_BACK = 'nothing of this name is released or settled; recovery report names what is'
NOT_BY_A_WORD = 'no word ends the hold of an invoice that Finance knows; recovery report says under pages what does'
NO_SUCH_PAYMENT = 'no such payment stands here; recovery report names them'
NOTHING_TO_RELEASE = 'nothing holds this invoice that a release ends; recovery report names what does'
EVENT = 'have Stripe send %s again (Dashboard, Developers, Events)' + THEN_CHECK

BOOK_NOTHING = 'wait, and book nothing. Finance books it by itself when Stripe says how it ended'
ITS_INVOICE_IS_LOST = 'Finance does not know the invoice of this payment and will book it to no invoice. After that only a refund in full or recovery settled ends the hold on all pages, see pages. The money has to be in the books all the same: '
NOT_BY_HAND = '. Book nothing by hand: Finance books it when the event comes'
BRINGS_IT_TOO = 'the event that is named at %s brings this too: Finance then reads the whole payment. Book nothing by hand' + THEN_CHECK
ITS_NAME = 'THE-NAME-OF-THIS-LINE'
BY_HAND = 'book it by one correction, %s, with request_id %s and the same in its notes' + THEN_CHECK
LOOK_FIRST = 'first look at the entry %s, which has a line of its own here and may be for this one. When it is taken back: '
NAME_OF_ANOTHER = 'the entry %s (request_id %s) is %s, but the line whose name it carries is %s'
FITS_SEVERAL = 'the entry %s (request_id %s), %s, carries no name of a line of Stripe, and more than one would fit: %s'
SUM_OF_ANOTHER = 'the entry %s (request_id %s) is %s, and with this sum only another line is missing: %s'
TAKE_IT_OUT = '. Take it back by a correction that reverses %s, then do what stands at each line' + THEN_CHECK
WHOSE = 'THE-CLIENT-WHO-PAID-IT'
THE_LOSS_BACK = 'first take back its entry of the loss, %s, by an exact reversal: POST /fin/v1/journal/zbm/corrections with that name as reverses_entry_id; it moves %s back from 2070 to 1300. Then '
BOTH_STAY = ('. Finance had this money on 2070, and takes there only the exact reversal of an entry, and none fits here. So once he has been given it back, 1100 and 2070 both stay at minus %s in the trial balance. '
             'Leave it so, and tell it to the coordinator of this project')
LOST_FOR_GOOD = 'Finance has closed this dispute as lost and takes no event of it any more, so this is booked by hand: '
NEVER_BOOKED = 'this payment failed before Finance had booked it, so Finance books nothing of it, and no event brings it'
IT_STAYS = '. This entry stays, also if the client pays again: Finance then books only the new money'
MAY_COME_LATER = '. If money of this payment moves again later (a refund, a dispute), Finance books this too: then the daily comparison names the entry, and it is taken back by a correction that reverses it'
ONE_ENTRY = 'one entry by hand for all of them: a correction, %s, with request_id %s and the same in its notes' + THEN_CHECK
TAKE_IT_BACK = 'take the entry %s back by a correction that reverses it: %s is on its way, and Finance books it by itself when it arrives' + THEN_CHECK
LOOK_AT_THE_BANK = ('decisions made after %s (a hold, a stop, an acceptance, an invoice, an approval) are at no provider. Money that came by bank after it is not at Stripe either: '
                    'look at the statement of the bank before anybody is asked to pay, and enter its lines again. Nor is the money that went out by bank or rail after it (a vendor of a media buy, a payout to a creator, '
                    'a refund or a transfer that is not at Stripe): look at the statements of the bank and of the rail before any of it is paid again')

# Why the books are not compared, and what to do about it
KEY, NO_RIGHT, OTHER_KEY, NO_KEY = 'stripe refuses the key', 'the key lacks a right', 'the key is of another account or mode', 'this service has no key of stripe'
STRIPE_AWAY, SHORT, NEWS = 'stripe gives no answer', 'the lists of stripe are not whole', 'stripe shows something that this program does not know'
BOOKS, OWNERS, VOLUME = 'the log of finance is not proved', 'finance or the ledger gives no answer', 'a file on the volume of the coordinator is not usable'
BUSY, HANGS, UNKNOWN = 'the services are shut or a backup is under way', 'a comparison does not come to an end', 'the cause is not known'
TO_DO = {
    KEY: NEW_KEY, OTHER_KEY: NEW_KEY, NO_KEY: GIVE_KEY, NO_RIGHT: 'at Stripe give the key all of these rights to read: ' + RIGHTS + THEN_CHECK,
    STRIPE_AWAY: 'look at the status page of Stripe. When it answers: recovery check', SHORT: 'recovery check. If that is refused for the same reason: ' + CALL, NEWS: CALL, BOOKS: CALL + ' first, and deploy nothing',
    OWNERS: 'recovery check. If that is refused too: look at the logs of finance and of the ledger, and ' + CALL, VOLUME: CALL,
    BUSY: 'end what keeps the services shut, or wait for the end of the backup. Then recovery check', HANGS: 'deploy the coordinator again', UNKNOWN: 'recovery check, and ' + CALL}

# ---- the mails about everything else
REFUSED_UNTIL = '. Until then every backup is refused, of all five'
NO_MORE_CLIENTS = 'the larger storage has to go in now, each paid invoice fills it, whoever it belongs to; ' + CALL
BACKUP_REFUSED = {  # by the word of the refusal; the others are HELPS
    'STORE_OVER_ITS_BACKUP_LIMIT': NO_MORE_CLIENTS,
    'NO_ROOM_FOR_A_BACKUP': CALL + ': the volume of %(who)s has no room for a backup',
    **{word: HELPS[word] for word in ('THE_COORDINATOR_HAS_NO_ROOM_FOR_A_BACKUP_AND_ITS_WAY_BACK', 'THE_COORDINATOR_CANNOT_WRITE', 'THE_SERVICE_WOULD_NOT_START_AGAIN_ITS_LOG_NAMES_THE_LIST_TO_BE_APPROVED', 'OWNER_CAPACITY_POLICY_MISMATCH')}}
SAME_CAUSE = '. If the cause stays, the next one is refused as well'
LOOK_AT_THE_LOGS = 'look at the logs of backup-trigger and of the coordinator at that time' + SAME_CAUSE
LOOK_AT_THE_LINE = 'look at the line BACKUP_REFUSED in the log of the coordinator' + SAME_CAUSE
ONLY_WHAT_CANNOT_WAIT = CALL + '; deploy only what cannot wait'
MEASURE = 'look at the log of %(who)s, and deploy %(who)s again'
CONTRADICTS = CALL + '; its log and the Ledger contradict each other in another way. Deploy nothing'
NOBODY_KNOWS = 'look at the logs of %(who)s and of the ledger, and ' + CALL + '. Deploy nothing until then'
DAMAGED = 'deploy %(who)s again, then repair reopen. It is checked in full when it starts; for that all five are shut, and if the damage is real they stay shut until a recovery. If the business is in use, ' + FIRST
NO_ANSWER = 'deploy %(who)s again. If it does not open by itself within a minute: repair reopen'
KEEP_THIS_MAIL = 'Keep this mail. If the volumes are lost, a recovery needs exactly the next line. It is no secret. Copy it whole into BACKUP_RECOVERY_REQUEST, runbook, fresh-volume recovery:'
HOW_OLD = 'This is the backup of %s, %s. What was written since is not in it'
A_NEWER_ONE = 'The newest one is in the last mail BACKUP DONE, and at the top of last-good-three.json in the folder control of each old volume. If there is a newer one than this, it needs six new empty volumes again'
TOO_OLD = 'It is older than 48 hours, so by this request nothing is begun. ' + A_NEWER_ONE.split('. ')[0] + '. If there is no newer one, or you want this one, put ,"older":"%s" into BACKUP_RECOVERY_REQUEST before its last bracket, then recover-trigger'
NOT_YET = 'So nobody knows how old it is, and by this request nothing is begun. Here it is %s: compare that with your own clock. If the clock here is wrong, give recover-trigger again when it is right. If it is right, that of the backup was wrong, which harms nothing in it: put ,"older":"%s" into BACKUP_RECOVERY_REQUEST before its last bracket, then recover-trigger'
NOT_READ = 'By this request nothing is begun. BACKUP_RECOVERY_REQUEST, line %d: %s. Copy it again: {"kind":"recover","selection":{...},"scope":{"account":"acct_...","mode":"LIVE","accepted":"none"}}. The part behind "selection": is that of the last mail BACKUP DONE, or an entry of last-good-three.json, from its { to its }, nothing changed in it'
NO_MAIL_NO_BACKUP = 'This mail comes after every good backup. If one night it does not come, there was none that night, or nobody can tell you.'
KEEP_VOLUME = 'keep the volume of the coordinator, and look whether the next backup is good: that ends this'
WAIT = 'wait until that has ended. The next mail then names the command'
READS_ITS_LOG = CALL + ', who reads its log first'
NOT_SETTLED = READS_ITS_LOG + '. Restart or replace no program before: that breaks what is still going on'
NOT_HEARD = 'look in Railway whether the coordinator runs. If it has stopped, deploy it again. If it runs, leave it alone and ' + CALL
INCIDENTS = 'see the runbook, finite incidents'
SEE_RECOVERY = 'see the runbook, fresh-volume recovery'
NOT_NOW = 'NOT NOW, but when it has ended: '
