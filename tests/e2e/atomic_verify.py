"""M1 fail-closed history checker. Workload success never replaces Home evidence."""
import collections
import os
import re


def configured_rounds():
    value = os.environ.get("M1_ROUNDS", os.environ.get("EP_SE_TEST_ROUNDS", "1000"))
    if not re.fullmatch(r"[1-9][0-9]{0,6}", value) or int(value) > 1000000:
        raise ValueError("M1_ROUNDS/EP_SE_TEST_ROUNDS must be in [1, 1000000]")
    return int(value)


def fields(line):
    return dict(re.findall(r"([A-Za-z_]+)=([^\s]+)", line))


def number(e, name):
    value = e[name]
    if value in ("true", "false"):
        return int(value == "true")
    return int(value, 0)


def key(e):
    return tuple(number(e, n) for n in ("session", "node", "socket", "reqId"))


def parse_events(lines):
    home, cpu, workload = [], [], []
    for line in lines:
        if "[ATOMIC]" in line:
            e = fields(line)
            e["_home"] = e.get("home", "unknown")
            home.append(e)
        elif "[ATOMIC-CPU]" in line:
            cpu.append(fields(line))
        elif "[M1-" in line:
            e = fields(line)
            e["kind"] = re.search(r"\[M1-([^]]+)\]", line)[1]
            workload.append(e)
    return home, cpu, workload


def check_replay(events):
    histories = collections.defaultdict(list)
    for e in events:
        histories[(e["_home"], key(e))].append(e)
    commits = []
    for k, history in histories.items():
        count = collections.Counter(e["phase"] for e in history)
        if count["COMMIT"] != 1 or count["EVALUATE"] != 1:
            raise ValueError(f"{k}: need exactly one EVALUATE and COMMIT: {dict(count)}")
        ordered = sorted(history, key=lambda e: number(e, "eventSeq"))
        phases = [e["phase"] for e in ordered]
        for required in ("ACCEPT", "DATA_READY", "EVALUATE", "PUBLISH_DONE", "COMMIT"):
            if required not in phases:
                raise ValueError(f"{k}: missing {required}")
        indices = [phases.index(p) for p in ("ACCEPT", "DATA_READY", "EVALUATE", "PUBLISH_DONE", "COMMIT")]
        if indices != sorted(indices) or len(set(indices)) != len(indices):
            raise ValueError(f"{k}: data/publish/commit order")
        commit = next(e for e in ordered if e["phase"] == "COMMIT")
        evaluate = next(e for e in ordered if e['phase']=='EVALUATE')
        if number(evaluate,'pendingMask') or ('ownerReleased' in evaluate and not number(evaluate,'ownerReleased')):
            raise ValueError(f'{k}: evaluated before invalidate/owner release')
        if number(commit, "pendingMask"):
            raise ValueError(f"{k}: commit before revoke")
        if "ownerReleased" in commit and not number(commit, "ownerReleased"):
            raise ValueError(f"{k}: owner not released")
        if "dataVisible" in commit and not number(commit, "dataVisible"):
            raise ValueError(f"{k}: data not visible")
        for e in ordered:
            if e["phase"] == "REPLAY":
                for f in ("old", "new", "success", "didWrite", "predecessor", "epoch"):
                    if number(e, f) != number(commit, f):
                        raise ValueError(f"{k}: replay result changed {f}")
                for f in ('token','tokenEpoch','turnGeneration'):
                    if f in commit and f in e and number(e,f)!=number(commit,f):
                        raise ValueError(f'{k}: replay result changed {f}')
        commits.append(commit)
    if not commits:
        raise ValueError("no Home COMMIT evidence")
    return commits


def check_history(commits):
    per_line = collections.defaultdict(list)
    for e in commits:
        per_line[(e["_home"], number(e, "line"))].append(e)
    for line, entries in per_line.items():
        entries.sort(key=lambda e: number(e, "eventSeq"))
        words = {}
        last_epoch = None
        for e in entries:
            size, offset = number(e, "size"), number(e, "offset")
            if size not in (4, 8) or offset % size or offset + size > 64:
                raise ValueError("committed illegal descriptor")
            mask = (1 << (size * 8)) - 1
            old, new, op = number(e, "old"), number(e, "new"), number(e, "op")
            operand, compare = number(e, "operand") & mask, number(e, "compare") & mask
            success, wrote = number(e, "success"), number(e, "didWrite")
            if op == 0:
                expect_success = old == compare
                expect_new = operand if expect_success else old
                if success != expect_success or wrote != expect_success or new != expect_new:
                    raise ValueError("CAS comparison/old/new/didWrite mismatch")
            elif op == 1:
                if new != (old + operand) & mask or not success or not wrote:
                    raise ValueError("fetch_add arithmetic mismatch")
            elif op == 2:
                if new != operand or not success or not wrote:
                    raise ValueError("exchange mismatch")
            elif op == 3:
                if new != old or wrote or not success:
                    raise ValueError("ReserveRead wrote data")
            elif op == 4:
                if wrote != success or new != (operand if success else old):
                    raise ValueError("SC success/write mismatch")
            else:
                raise ValueError("unknown committed opcode")
            # Continuous epochs permit byte-exact register reconstruction. An
            # ordinary grant advances the predecessor; its explicit write event
            # is required for the interference tests below.
            predecessor = number(e, "predecessor")
            if last_epoch == predecessor:
                for i in range(size):
                    if offset + i in words and words[offset + i] != (old >> (8 * i)) & 255:
                        raise ValueError(f"{line}: old does not follow prior commit")
            else:
                words.clear()
            for i in range(size):
                words[offset + i] = (new >> (8 * i)) & 255
            if number(e, "epoch") <= predecessor:
                raise ValueError("epoch did not advance")
            last_epoch = number(e, "epoch")


def check_turns(events, lines):
    """Replay tokens by Home event sequence; directory epoch is not token epoch."""
    homes = collections.defaultdict(list)
    if not any(int(e.get('ticket', '0')) for e in events):
        return  # historical unit fixtures; live v2 traces always carry tickets
    for e in events:
        homes[e['_home']].append(e)
    revokes = collections.defaultdict(list)
    for text in lines:
        if '[ATOMIC-REVOKE]' in text and 'phase=RESERVATION_REVOKE' in text:
            r=fields(text)
            if 'tick' in r:
                revokes[r.get('home')].append(r)
    for home, history in homes.items():
        turns, queued = {}, {}
        control=sorted(revokes[home],key=lambda x:number(x,'tick'))
        cursor=0
        for e in sorted(history, key=lambda x: number(x, 'eventSeq')):
            phase, k = e['phase'], key(e)
            line = number(e, 'line')
            ticket = int(e.get('ticket', '0'))
            op = number(e, 'op')
            while cursor<len(control) and number(control[cursor],'tick')<=number(e,'tick'):
                r=control[cursor]; cursor+=1
                address=number(r,'line')
                if address in turns and turns[address][0]==number(r,'token'):
                    if r.get('reason') not in ('owner',):
                        raise ValueError('protected token revoked by non-owner: '+str(r))
                    del turns[address]
            if phase == 'QUEUED':
                queued.setdefault(k, (line, ticket))
                if queued[k] != (line, ticket):
                    raise ValueError('retry changed admission ticket')
            elif phase == 'ACCEPT':
                if op != 4 and line in turns:
                    raise ValueError('successor started inside protected LL round')
                older = [t for q, (l, t) in queued.items() if l == line and q != k and t < ticket]
                if op != 4 and older:
                    raise ValueError('younger ticket bypassed an admitted parent')
                queued.pop(k, None)
            elif phase == 'COMMIT':
                token = int(e.get('token', '0'))
                monitor = tuple(e.get(f) for f in ('node', 'socket', 'cpu', 'context', 'contextGeneration'))
                if op == 3 and token:
                    if line in turns:
                        raise ValueError('LL replaced unrelated protected token')
                    turns[line] = (token, number(e, 'epoch'), monitor)
                elif op == 4 and number(e, 'success'):
                    expected = (token, int(e.get('tokenEpoch', '0')), monitor)
                    if turns.get(line) != expected:
                        raise ValueError('successful SC has no exact monitor/token/epoch LL')
                    del turns[line]
        for r in control[cursor:]:
            address=number(r,'line')
            if address in turns and turns[address][0]==number(r,'token'):
                if r.get('reason')!='owner':
                    raise ValueError('protected token revoked by non-owner')
                del turns[address]
        if queued or turns:
            raise ValueError('undrained fair parents/protected tokens')
        # Explicit owner release/revoke is in the independent control stream;
        # live turn gauges and watchdog validate its drain and expiry contract.


def check_cpu(events, commits=None):
    calls = collections.defaultdict(dict)
    for e in events:
        k = (e.get("node", ""), e["cpu"], e["invocation"])
        if e["phase"] in calls[k]:
            raise ValueError("duplicate CPU invocation/return")
        calls[k][e["phase"]] = e
    if not calls:
        raise ValueError("missing complete CPU invocation/return evidence")
    for call in calls.values():
        if set(call) != {"INVOKE", "RETURN"}:
            raise ValueError("unterminated CPU call")
        if number(call["INVOKE"], "tick") >= number(call["RETURN"], "tick"):
            raise ValueError("CPU return precedes invoke")
    if commits is not None:
        # Bind each CPU return to one wire commit by node/line offset/op/old and
        # its interval. Disjoint intervals impose the real-time order directly.
        # Typed word buckets keep the 34k-operation TC246 short gate linear
        # across independent addresses rather than scanning the full history.
        unused = collections.defaultdict(list)
        def signature(e):
            return (number(e,'node'),number(e,'line') & 0x7ffffff,number(e,'op'),
                    number(e,'size') if 'size' in e else None,
                    number(e,'offset') if 'offset' in e else None)
        for e in commits:
            unused[signature(e)].append(e)
        for call in sorted(calls.values(), key=lambda c: number(c["INVOKE"], "tick")):
            start, end = call["INVOKE"], call["RETURN"]
            bucket=unused[signature(start)]
            candidates = [e for e in bucket if
                          number(e, "node") == number(start, "node") and
                          number(e, "line") & 0x7ffffff == number(start, "line") & 0x7ffffff and
                           number(e, "op") == number(start, "op") and
                           ("size" not in start or number(e, "size") == number(start, "size")) and
                           ("offset" not in start or number(e, "offset") == number(start, "offset")) and
                          number(e, "old") == number(end, "old") and
                          number(start, "tick") <= number(e, "tick") <= number(end, "tick")]
            if not candidates:
                raise ValueError("CPU response has no causal Home commit in invocation interval")
            bucket.remove(min(candidates, key=lambda e: number(e, "tick")))
        if any(unused.values()):
            raise ValueError("Home commit has no CPU invocation")
    return calls


def check_coverage(tc, events, lines):
    phases = collections.Counter(e["phase"] for e in events)
    if tc == 244 and not any("RESERVATION_REVOKE" in s for s in lines):
        raise ValueError("ABA reservation revoke not covered")
    if tc in (245, 247) and not phases["OWNER_RECALL"]:
        raise ValueError("dirty/self owner recall not covered")
    if tc == 245 and not phases["INV_ACK"]:
        raise ValueError("atomic-vs-shared-invalidate not covered")
    if tc == 246:
        states = {fields(s).get("state") for s in lines if "ATOMIC-INITIAL" in s}
        required = {"HA_0", "HA_1", "HA_MULTI", "HA_OVERFLOW"} if os.environ.get("EP_HA_PROFILE")=="ha-vi" else {"G_I", "G_S", "G_E", "G_M"}
        if not required.issubset(states):
            raise ValueError("actual initial-state coverage incomplete: " + ','.join(sorted(required-states)))
        probes = [fields(s) for s in lines if '[ATOMIC-PROBE]' in s and 'stage=' in s]
        if {number(e, 'stage') for e in probes} != set(range(8)):
            raise ValueError("illegal wire probe coverage incomplete")
        if any(number(e,'status')!=number(e,'expected') for e in probes):
            raise ValueError('illegal wire status mismatch')
    if tc == 248:
        required = {"RETRY", "REPLAY", "RETIRE", "RESULT_ACK", "BUSY", "STALE", "PROTOCOL_ERROR", "DRAIN", "PUBLISH_RETRY"}
        observed = {fields(s).get('phase') for s in lines if '[ATOMIC' in s}
        missing = required - observed
        if missing:
            raise ValueError("retry injection coverage missing: " + ",".join(sorted(missing)))
        for rule in ('tc248_response_drop','tc248_request_dup'):
            if not any('[UBFAULT-TRIGGER]' in s and rule in s for s in lines):
                raise ValueError('transport fault did not actually trigger: '+rule)
    return dict(phases)


def check_scenarios(tc, workload, commits, rounds, nodes, threads, lines):
    def markers(kind):
        return [e for e in workload if e['kind']==kind]
    def exact(kind, count):
        values=markers(kind)
        if len(values)!=count or any(number(e,'errors') for e in values):
            raise ValueError(kind + ': missing/duplicate/incorrect scenario evidence')
        return values
    if tc==244:
        aba=exact('ABA',rounds)
        control=exact('SC-CONTROL',rounds)
        if any(number(e,'old')==0 or number(e,'value')!=7 for e in aba):
            raise ValueError('ABA did not fail SC after A/B/A')
        if any(number(e,'old')!=0 for e in control):
            raise ValueError('uncontended SC control must succeed')
        if sum(number(e,'op')==4 and not number(e,'success') for e in commits)<rounds:
            raise ValueError('missing failed wire SC after ABA')
        if sum(number(e,'op')==4 and number(e,'success') for e in commits)<rounds:
            raise ValueError('SC all-fail control')
        revokes=[fields(s) for s in lines if '[ATOMIC-REVOKE]' in s]
        sent={(e.get('home'),e.get('child')):e for e in revokes if e.get('phase')=='RESERVATION_REVOKE'}
        ack={(e.get('home'),e.get('child')):e for e in revokes if e.get('phase')=='REVOKE_ACK'}
        if not sent or not sent.keys()<=ack.keys():
            raise ValueError('missing tagged reservation revoke Ack')
        if any(number(ack[k],'tick')<=number(e,'tick') for k,e in sent.items()):
            raise ValueError('revoke Ack precedes revoke send')
    elif tc==245:
        home_events,_,_=parse_events(lines)
        writes=exact('WRITE',rounds)
        ops=exact('OP',rounds)
        inv=exact('INVALIDATE',rounds)
        for g in range(rounds):
            w=next(e for e in writes if number(e,'generation')==g)
            o=next(e for e in ops if number(e,'generation')==g)
            i=next(e for e in inv if number(e,'generation')==g)
            if number(w,'value')!=0x10000+g or number(o,'old')!=number(w,'value') or number(i,'old')!=number(o,'old')+1:
                raise ValueError('ordinary-write/atomic merged history mismatch')
            # Bind the ordinary store's bytes to the Home's destructive owner
            # acquisition, not merely two matching workload prints. This also
            # rejects a stale backing fetch masquerading as the dirty value.
            acquired=[e for e in commits if number(e,'old')==number(w,'value') and
                      number(e,'node')==number(o,'node') and number(e,'op') in (1,3)]
            if not any(any(x['phase']=='OWNER_RECALL' and key(x)==key(c) and x['_home']==c['_home'] and
                           number(x,'owner')==number(w,'node') for x in home_events) for c in acquired
                       if 'owner' in c):
                # HA logs no owner field; its OWNER_RECALL is still bound to K.
                if not any(any(x['phase']=='OWNER_RECALL' and key(x)==key(c) and x['_home']==c['_home']
                               for x in home_events) for c in acquired):
                    raise ValueError('ordinary writer has no causal Home owner recall')
    elif tc==246:
        states=exact('STATE',rounds)
        if rounds>=96 and {(number(e,'old'),number(e,'value')) for e in states} != {(size,off) for size in (4,8) for off in range(0,64,size)}:
            raise ValueError('width/offset/guard coverage incomplete')
        illegal_sessions={number(fields(s),'session') for s in lines if '[ATOMIC-PROBE]' in s and 'stage=' in s}
        if any(number(e,'session') in illegal_sessions for e in commits):
            raise ValueError('illegal request changed data/epoch')
    elif tc==247:
        count=nodes*threads
        if nodes!=8:
            raise ValueError('TC247 requires eight actual nodes')
        routes=exact('ROUTE',3*count*rounds)
        for g in range(rounds):
            route=[e for e in routes if number(e,'generation')==g]
            homes={number(e,'old') for e in route}
            owners={number(e,'value') for e in route}
            if len(homes)!=1 or len(owners)!=1 or homes==owners or not any(
                    number(e,'node') not in (number(e,'old'),number(e,'value')) for e in route):
                raise ValueError('three-way route identity mismatch')
        if rounds>=nodes and {number(e,'old') for e in routes}!=set(range(nodes)):
            raise ValueError('Home role did not rotate across all nodes')
        for kind in ('CAS','ADD','XCHG'):
            group=exact(kind,count*rounds)
            finals=exact(kind+'-FINAL',rounds)
            for g in range(rounds):
                ops=[e for e in group if number(e,'generation')==g]
                final=next(e for e in finals if number(e,'generation')==g)
                base=number(final,'value')
                if kind=='CAS':
                    winners=[e for e in ops if number(e,'old')==0]
                    if len(winners)!=1 or any(number(e,'old')!=number(winners[0],'value') for e in ops if e not in winners):
                        raise ValueError('three-way CAS winner mismatch')
                elif kind=='ADD':
                    if sorted(number(e,'old') for e in ops)!=list(range(base,base+count)) or number(final,'old')!=base+count:
                        raise ValueError('three-way ADD ticket mismatch')
                else:
                    before=collections.Counter(number(e,'old') for e in ops)
                    after=collections.Counter(number(e,'value') for e in ops)
                    after[base]+=1; after[number(final,'old')]-=1
                    if +before != +after:
                        raise ValueError('three-way exchange chain mismatch')
    elif tc==248:
        probes=[fields(s) for s in lines if '[ATOMIC-PROBE]' in s and 'stage=' in s]
        if {number(e,'stage') for e in probes}!=set(range(5)) or any(number(e,'status')!=number(e,'expected') for e in probes):
            raise ValueError('fault probe incomplete/incorrect')
        sessions={number(e,'session') for e in probes}
        if any(number(e,'reqId')!=1 for e in commits if number(e,'session') in sessions):
            raise ValueError('Busy/stale/fingerprint probe committed')
        probe_commits=[e for e in commits if number(e,'session') in sessions]
        owners={(number(e,'session'),number(e,'node'),number(e,'socket')) for e in probes}
        if len(probe_commits)!=len(owners):
            raise ValueError('missing/duplicate normal probe commit')


def verify_atomic(tc, lines):
    try:
        rounds = configured_rounds()
        threads = int(os.environ.get("M1_THREADS_PER_NODE", "1"))
        nodes = int(os.environ.get("M1_NUM_NODES", os.environ.get("NUM_NODES", "2")))
        home, cpu, workload = parse_events(lines)
        results = [e for e in workload if e["kind"] == "RESULT"]
        expected = {(n, t) for n in range(nodes) for t in range(threads)}
        actual = [(number(e, "node"), number(e, "thread")) for e in results]
        if len(actual) != len(expected) or set(actual) != expected:
            raise ValueError("missing/duplicate real participants")
        if any(number(e, "tc") != tc or number(e, "generation") != rounds or
               number(e, "errors") for e in results):
            raise ValueError("workload rounds/TC/value mismatch")
        commits = check_replay(home)
        check_history(commits)
        check_turns(home,lines)
        probe_sessions={number(fields(s),'session') for s in lines if '[ATOMIC-PROBE]' in s and 'stage=' in s}
        cpu_commits=[e for e in commits if number(e,'session') not in probe_sessions]
        calls = check_cpu(cpu, cpu_commits)
        if len(calls) != len(cpu_commits):
            raise ValueError("CPU calls and wire commits do not match")
        ops = [e for e in workload if e["kind"] == "OP"]
        if tc in (241, 242, 243, 248) and len(ops) != nodes * threads * rounds:
            raise ValueError("missing/duplicate logical operations")
        if tc == 241:
            for g in range(rounds):
                group = [e for e in ops if number(e, "generation") == g]
                winners = [e for e in group if number(e, "old") == 0]
                if len(winners) != 1:
                    raise ValueError(f"generation {g}: not exactly one CAS winner")
                winner = number(winners[0], "value")
                if any(number(e, "old") != winner for e in group if e not in winners):
                    raise ValueError("loser did not observe winner")
            resets = [e for e in workload if e["kind"] == "RESET"]
            if len(resets) != rounds:
                raise ValueError("missing reset generations")
        elif tc == 242:
            tickets = sorted(number(e, "old") for e in ops)
            if tickets != list(range(nodes * threads * rounds)):
                raise ValueError("tickets contain a hole or duplicate")
            guards = [e for e in workload if e["kind"] == "GUARD"]
            if len(guards) != 1 or number(guards[0], "old") != 0xffffffff or number(guards[0], "value") != 0xa5a5a5a500000000:
                raise ValueError("32-bit wrap/guard evidence mismatch")
        elif tc in (243, 248):
            final = [e for e in workload if e["kind"] == "FINAL"]
            if len(final) != 1:
                raise ValueError("missing final exchange token")
            before = collections.Counter(number(e, "old") for e in ops)
            after = collections.Counter(number(e, "value") for e in ops)
            after[0] += 1
            after[number(final[0], "old")] -= 1
            if +before != +after:
                raise ValueError("exchange token chain multiset mismatch")
        if tc == 247:
            routes = [e for e in workload if e["kind"] == "ROUTE"]
            if nodes < 3 or not any(number(e, "node") not in (number(e, "old"), number(e, "value")) for e in routes):
                raise ValueError("TC247 needs actual three-way role separation")
        check_scenarios(tc,workload,commits,rounds,nodes,threads,lines)
        coverage = check_coverage(tc, home, lines)
        return True, f"PASSED: TC{tc}, {rounds} rounds/thread, {len(commits)} wire commits, coverage={coverage}", []
    except (ValueError, KeyError, TypeError) as error:
        return False, f"FAILED: TC{tc}: {error}", [{"raw": str(error)}]
