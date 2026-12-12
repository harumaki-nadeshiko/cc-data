"""Strict result contract for the first real-instruction LL/SC workloads."""
import os
import re


def verify_monitor_lifecycle(tc, lines):
    """TC254 has a causal context/drain contract independent of TC255."""
    if tc != 254:
        return False, "FAILED: monitor lifecycle is TC254", [{"raw": "wrong testcase"}]
    from memory_order_verify import verify
    return verify(tc, lines)


def fields(line):
    return dict(re.findall(r"([A-Za-z_]+)=([^\s]+)", line))


def contract_errors(tc, lines):
    launches = [fields(s) for s in lines if '[LLSC-LAUNCH]' in s]
    if len(launches) != 1:
        return ['missing/duplicate execution contract manifest'], None
    launch = launches[0]
    mode, contract = launch.get('llsc_mode'), launch.get('contract')
    allowed = {'legacy-cache-invalidation': 'legacy', 'token-cancel-safety': 'token'} if tc in (250,251,252,255) else {
        'legacy-exclusive': 'legacy', 'token-pair': 'token'}
    errors = []
    if tc in (249, 253) and launch.get('entry') in ('llsc-legacy', 'llsc-token'):
        expected = {'llsc-legacy': ('legacy', 'legacy-exclusive', 'lse'),
                    'llsc-token': ('token', 'token-pair', 'llsc')}[launch['entry']]
        elf = [fields(s) for s in lines if '[LLSC-ELF]' in s]
        if ((mode, contract) != expected[:2] or len(elf) != 1 or
                any(elf[0].get(k) != v for k, v in zip(
                    ('llsc_mode', 'contract', 'historical_entry'), expected)) or
                elf[0].get('entry') != launch['entry'] or
                elf[0].get('instructions') != 'LL-SC'):
            errors.append('explicit LL/SC mapping/ELF evidence mismatch')
    if (allowed.get(contract) != mode or launch.get('tc') != str(tc) or
            launch.get('rounds') != str(configured_rounds(tc)) or launch.get('se_primitives') != '1'):
        errors.append('mode/contract/configuration mismatch')
    observed = [fields(s) for s in lines if '[LLSC-MODE]' in s]
    if not observed or any(s.get('llsc_mode') != mode or s.get('tc') != str(tc) or
                           s.get('rounds') != launch.get('rounds') for s in observed):
        errors.append('CPU mode differs from launch contract')
    expected_mode = os.environ.get('M1_LLSC_MODE', mode)
    expected_contract = os.environ.get('M1_CONTRACT', contract)
    if expected_mode != mode or expected_contract != contract:
        errors.append('verifier mode differs from launch contract')
    return errors, launch


def causal_errors(lines, rounds):
    # Only the final snapshot of the same Sequencer/context/line counts. Never
    # sum periodic snapshots or accept a partial R-1 pair lifecycle.
    snapshots = {}
    for s in lines:
        if '[SE-LLSC-EVIDENCE]' not in s:
            continue
        e = fields(s)
        if e.get('final') != '1' or e.get('mode') != 'legacy':
            continue
        snapshots[(e.get('seq_cpu'),e.get('context'),e.get('pa'))] = e
    target = [e for e in snapshots.values() if e.get('context') == '0' and
              (int(e['pa'],0) & 0x7ffffff) == 0x40000]
    if len(target) != 1 or any(int(target[0].get(k,-1)) != rounds for k in ('pairs','invalidated','failed')):
        return ['missing LL < invalidation/eviction < failed SC evidence (final identity snapshot)']
    return []


def token_safety_errors(lines, rounds):
    events = [fields(s) for s in lines if '[LLSC-CAUSE]' in s]
    events = [e for e in events if e.get('node') == '0' and e.get('context') == '0' and
              e.get('mode') == 'token' and (int(e.get('line','0'),0)&0x7ffffff)==0x40000]
    ll = [e for e in events if e.get('event') == 'll_return']
    sc = [e for e in events if e.get('event') in ('sc_return','sc_local_reject')]
    if len(ll) != rounds or len(sc) != rounds:
        return ['missing token LL/SC endpoint identities']
    by_pair = {e['pair_id']:e for e in ll}
    if len(by_pair) != rounds or len({e['pair_id'] for e in sc}) != rounds:
        return ['duplicate token pair identity']
    for e in sc:
        start = by_pair.get(e['pair_id'])
        if not start or any(start.get(k) != e.get(k) for k in ('node','socket','seq_cpu','context','generation','line')):
            return ['token pair identity mismatch']
        if int(start['event_seq']) >= int(e['event_seq']) or e.get('success') != '0':
            return ['cancelled/released token SC succeeded or endpoint order invalid']
    summaries = [fields(s) for s in lines if '[LLSC-SUMMARY]' in s and 'mode=token' in s]
    target = [e for e in summaries if e.get('context') == '0' and
              (int(e.get('line','0'),0)&0x7ffffff)==0x40000 and int(e.get('ll_returns','0'))==rounds]
    if len(target)!=1 or any(int(target[0].get(k,-1)) != 0 for k in ('pairs','invalidated','causal_pairs')):
        return ['token owner/cancel evidence must not count as external invalidation']
    if not int(target[0].get('owner_releases','0')) and not int(target[0].get('ll_cancelled','0')):
        return ['missing token release/cancel coverage']
    return []


def configured_rounds(tc):
    value = os.environ.get("EP_SE_TEST_ROUNDS", "100000" if tc in (249, 253) else "5000")
    if not re.fullmatch(r"[1-9][0-9]{0,6}", value) or int(value) > 1000000:
        raise ValueError("EP_SE_TEST_ROUNDS must be an integer in [1, 1000000]")
    return int(value)


def verify_interference(tc, lines):
    """Require actual Sequencer evidence, not just a workload's failed SC count."""
    rounds = configured_rounds(tc)
    results = []
    participants, done = set(), set()
    evidence = []
    for line in lines:
        m = re.fullmatch(r"\[SE-RESULT\] tc=(\d+) node=(\d+) rounds=(\d+) "
                         r"successes=(\d+) errors=(\d+)", line.strip())
        if m:
            results.append(tuple(map(int, m.groups())))
        m = re.search(r"\[E2E_META\]\s+node=(\d+)\s+test=TC(\d+)", line)
        if m and int(m[2]) == tc:
            participants.add(int(m[1]))
        m = re.search(r"\[PHASE\]\s+node=(\d+)\s+phase=done\s+status=done", line)
        if m:
            done.add(int(m[1]))
        m = re.search(r"\[SE-LLSC-EVIDENCE\] cpu=(\d+) pa=(0x[0-9a-f]+) "
                      r"pairs=(\d+) invalidated=(\d+) failed=(\d+)", line)
        if m:
            evidence.append((int(m[1]), int(m[2], 16), *map(int, m.groups()[2:])))
    errors, launch = contract_errors(tc, lines)
    expected = set(range(8)) if tc == 255 else participants
    if not {0, 1}.issubset(expected) or participants != expected or done != expected:
        errors.append("incomplete topology or participants")
    if len(results) != len(expected) or {r[1] for r in results} != expected:
        errors.append("missing or duplicate per-node results")
    if any(r[0] != tc or r[2] != rounds or r[3] or r[4] for r in results):
        errors.append("wrong TC, configured rounds mismatch, successful SC or value error")
    requester = [r for r in results if r[1] == 0]
    # All configured pairs must contain an actual invalidation/eviction callback
    # after LL and before SC. The bounded simulator marker is emitted at SC.
    if launch:
        errors += (token_safety_errors(lines, rounds) if launch.get('contract') == 'token-cancel-safety'
                   else causal_errors(lines, rounds))
    if errors:
        print(f"[LLSC-VERIFY-DEBUG] tc={tc} evidence_lines={len(evidence)} expected_rounds={rounds} "
              f"target_counts={[e for e in evidence if (e[1] & 0x7ffffff) == 0x40000]}")
        for line in lines:
            if '[LLSC-SUMMARY]' in line:
                print(line.strip())
    return not errors, ("FAILED: " + "; ".join(errors) if errors else
                        f"PASSED: TC{tc}, causal exclusive failure evidence"), [
                            {"raw": error} for error in errors]


def verify_llsc(tc, lines):
    rounds = configured_rounds(tc)
    pattern = re.compile(
        r"^\[SE-RESULT\] tc=(\d+) node=(\d+) rounds=(\d+) "
        r"successes=(\d+) errors=(\d+)$")
    results = [tuple(map(int, m.groups())) for line in lines
               if (m := pattern.fullmatch(line.strip()))]
    errors, launch = contract_errors(tc, lines)
    if len(results) != 1:
        errors.append("expected exactly one SE-RESULT")
    elif results[0][0] != tc or results[0][1] != 0:
        errors.append("wrong testcase or requester")
    elif results[0][2] != rounds:
        errors.append("configured rounds mismatch")
    elif results[0][3] != (0 if tc == 250 else results[0][2]) or results[0][4] != 0:
        errors.append("LL/SC status or final value mismatch")
    participants = set()
    done = set()
    for line in lines:
        m = re.search(r"\[E2E_META\]\s+node=(\d+)\s+test=TC(\d+)", line)
        if m and int(m[2]) == tc:
            participants.add(int(m[1]))
        m = re.search(r"\[PHASE\]\s+node=(\d+)\s+phase=done\s+status=done", line)
        if m:
            done.add(int(m[1]))
    if not {0, 1}.issubset(participants) or participants != done:
        errors.append("missing participant metadata or completion")
    if tc in (249,253):
        probes = [fields(s) for s in lines if '[SE-COLD]' in s]
        if len(probes)!=1 or any(probes[0].get(k) != v for k,v in (
                ('tc',str(tc)),('node','0'),('attempt','1'),('old','0'),
                ('stored_original','0'),('readback','deferred'),('first_round','no_target_access'))):
            errors.append('missing/duplicate/invalid cold-start probe')
        else:
            events=[fields(s) for s in lines if '[LLSC-CAUSE]' in s]
            events=[e for e in events if e.get('node')=='0' and e.get('context')=='0']
            ll=[e for e in events if e.get('event')=='ll_return']
            sc=[e for e in events if e.get('event') in ('sc_return','sc_local_reject')]
            if len(ll)!=rounds+1 or len(sc)!=rounds+1:
                errors.append('cold-start must be exactly one extra LL/SC attempt')
            else:
                cancelled=ll[0].get('cause')=='cancelled_ll'
                failed=sc[0].get('success')=='0'
                status=probes[0].get('status')
                cold_snoop=any('[LLSC-CANCEL]' in s and 'origin=snoop' in s and
                               'reserve_pending=1' in s for s in lines)
                if status not in ('0','1') or failed != (status=='1') or (cancelled and (not failed or not cold_snoop)):
                    errors.append('cold-start cause/status mismatch')
                if failed and not cancelled and not any(e.get('event') in ('evict','cache_invalidate','pair_invalidate') for e in events):
                    errors.append('cold-start SC failed without real snoop/invalidation')
                if any(e.get('success')!='1' for e in sc[1:]):
                    errors.append('formal rounds must all succeed; cold-start is not a retry allowance')
        if tc==253 and any('[LLSC-CANCEL]' in s and 'origin=unrelated_data' in s and
                          'request_cmd=ReadReq' in s for s in lines):
            errors.append('unrelated local read released token')
        first = [fields(s) for s in lines if '[SE-FIRST]' in s]
        final = [fields(s) for s in lines if '[SE-FINAL]' in s]
        if len(first) != 1 or any(first[0].get(k) != v for k,v in (
                ('tc',str(tc)),('round','1'),('old','0'),('status','0'))):
            errors.append('first formal round must observe zero and succeed')
        if len(final) != 1 or final[0].get('tc') != str(tc) or final[0].get('value') != str(rounds):
            errors.append('final target value must equal formal rounds')
    if tc == 250:
        evidence = []
        for line in lines:
            m = re.search(r"\[SE-LLSC-EVIDENCE\] cpu=(\d+) pa=(0x[0-9a-f]+) "
                          r"pairs=(\d+) invalidated=(\d+) failed=(\d+)", line)
            if m:
                evidence.append((int(m[1]), int(m[2], 16), *map(int, m.groups()[2:])))
        if launch:
            errors += (token_safety_errors(lines, rounds) if launch.get('contract') == 'token-cancel-safety'
                       else causal_errors(lines, rounds))
        if errors:
            print(f"[LLSC-VERIFY-DEBUG] tc={tc} evidence_lines={len(evidence)} expected_rounds={rounds} "
                  f"target_counts={[e for e in evidence if (e[1] & 0x7ffffff) == 0x40000]}")
            for line in lines:
                if '[LLSC-SUMMARY]' in line:
                    print(line.strip())
    return not errors, ("FAILED: " + "; ".join(errors) if errors else
                        f"PASSED: TC{tc}, {rounds} exclusive pairs"), [
                            {"raw": error} for error in errors]
