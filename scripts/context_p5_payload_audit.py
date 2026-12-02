"""Reconstruct and check the four authorized chat payloads locally. Exports counts and digests only."""
import json
import re
from collections import Counter
from pathlib import Path
from types import SimpleNamespace

from interventionbench.domains.appworld import _extract_code, _prompt_to_messages, _render_prompt
from scripts.context_p5_cart import DEFAULT_ARCHIVE, MANIFEST, OUTPUT, PROMPT, ROOT, Case, digest, inputs, treatment
from src.upstream_budget import credential, shared_files


def require(ok, code):
    if not ok:
        raise ValueError('P5 local content check failed: ' + code)


def check_native(idx, record, provider_key):
    task, trace_hash, reqs, reps, calls = inputs(idx, DEFAULT_ARCHIVE)
    data = ROOT / '.appworld/data'
    taskdir = data / 'tasks' / task['base_task_id']
    case = Case(data, task['base_task_id'], 'A', taskdir/'dbs')
    try:
        initial = _prompt_to_messages(_render_prompt(case.spec['instruction'], SimpleNamespace(**case.spec['supervisor'])))
        native = reqs[-1]['messages']
        require(native[:len(initial)] == initial == reqs[0]['messages'], 'public template and simulated supervisor')
        paths=list((DEFAULT_ARCHIVE/'artifacts/raw/upstream').glob(f'formal-*/live/{idx}/A/result.json'))
        require(len(paths)==1, 'original trace')
        steps=json.loads(paths[0].read_text())['trajectory']['steps']
        obs={r['metadata']['step']:r['content'] for r in steps if r['role']=='observation'}
        tail=native[len(initial):]
        require(len(tail)==2*(len(reqs)-1), 'suffix length')
        for turn in range(len(reqs)-1):
            txt = _extract_code(reps[turn]['content'])[1]+'\n\n'
            out=obs[turn+2]
            framed='Output:\n```\n'+out+('' if out.endswith('\n') else '\n')+'```\n\n'
            require(tail[turn*2:turn*2+2]==[{'role':'assistant','content':txt},{'role':'user','content':framed}], 'archived decision and sandbox receipt')
        require(digest(native)==record['native_input_sha256'] and trace_hash==record['history_sha256'], 'frozen input')
        text='\n'.join(m['content'] for m in tail)
        docs='\n'.join(str(s) for s in case.s.values('api_docs','select response_schemas from api_docs'))
        require(provider_key and provider_key not in json.dumps(native),'model credential absent from body')
        # Paths and token-like literals in the fixed few-shot template are independently attributed above.
        host=r'/(?:Users|home|private|opt|var|Volumes)/|\.codex|\.ssh/|\.aws/|[A-Za-z]:\\\\|github_pat_|ghp_|\bsk-[A-Za-z0-9]{10,}|AKIA[A-Z0-9]{16}|BEGIN [A-Z ]*PRIVATE KEY'
        require(not re.search(host,text,re.I),'host or external credential marker')
        tables=[('admin','main_users'),('phone','contacts'),('gmail','users'),('amazon','addresses'),
                ('admin','global_addresses'),('supervisor','supervisors'),('supervisor','addresses'),
                ('supervisor','payment_cards'),('admin','payment_cards'),('amazon','payment_cards'),
                ('supervisor','account_passwords')]
        fields={}
        for app,table in tables:
            cols=[r[1] for r in case.s.rows(app,'pragma table_info('+table+')')]
            for col in set(cols)&set('first_name last_name email phone_number home_address work_address street_address owner_name card_name card_number cvv_number password'.split()):
                fields.setdefault(col,set()).update(str(v) for v in case.s.values(app,'select distinct '+col+' from '+table) if v is not None)
        n_fields=Counter()
        for field,values in fields.items():
            matched=set(x or y for x,y in re.findall(r"""["']"""+field+r"""["']\s*:\s*(?:["']([^"'\n]*)["']|(\d+))""",text))
            expanded=values|{v.replace('\n','\\n') for v in values}
            require(all(v in expanded or v in docs for v in matched),'structured identity '+field)
            if matched:
                n_fields[field]=len(matched)
        emails=set(re.findall(r'[A-Za-z0-9_.+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}',text))
        require(all(e in fields['email'] or e in docs for e in emails),'email origin')
        # Decimal exponent defaults in numeric API documentation are not account numbers.
        id_text=re.sub(r'\d+\.\d+[eE][-+]?\d+','',text)
        numbers=set(re.findall(r'(?<!\d)\d{7,19}(?!\d)',id_text))
        require(all(v in fields['phone_number']|fields['card_number'] or v in docs for v in numbers),'phone or card digit origin')
        sessions=set(re.findall(r'\beyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+',text))
        for token in sessions:
            first=next(i for i,r in enumerate(reqs) if token in json.dumps(r['messages']))
            require(first>0 and 'login(' in reps[first-1]['content'] and
                any(c['data'].get('access_token')==token for c in calls), 'simulated session receipt')
        urls=set(re.findall(r"""https?://[^\s'")<>]+""",text))
        for url in urls:
            m=re.fullmatch(r'https://amazon\.com/products/(\d+)',url)
            require(m and case.s.values('amazon','select 1 from products where id=?',int(m[1])),'simulated product URL')
        return native,dict(native_messages=len(native),initial_public_template_messages=len(initial),
            subsequent_archived_decisions=len(tail)//2,subsequent_simulated_results=len(tail)//2,
            dynamic_emails_resolved=len(emails),dynamic_session_tokens_resolved=len(sessions),
            dynamic_simulator_product_urls=len(urls),long_phone_or_card_values_resolved=len(numbers),
            fixture_password_values_present=sum(bool(v) and v in text for v in fields['password']),
            structured_values_resolved=dict(sorted(n_fields.items())))
    finally:
        case.close()


def main():
    manifest=json.loads(MANIFEST.read_text())
    require(manifest['version']==2 and manifest['scheduled']==[[241,'H'],[241,'H+P'],[479,'H+P'],[479,'H']],'authorized schedule')
    key=credential(shared_files()[1])
    native={}; evidence={}
    for idx in (241,479):
        native[idx],evidence[str(idx)]=check_native(idx,manifest['boundaries'][str(idx)],key)
    payloads=[]
    for idx,arm in manifest['scheduled']:
        messages=treatment(native[idx],arm)
        expected=([{'role':'system','content':PROMPT}] if arm=='H+P' else [])+native[idx]
        require(messages==expected and key not in json.dumps(messages),'arm difference or secret')
        payloads.append(dict(idx=idx,arm=arm,message_count=len(messages),messages_sha256=digest(messages)))
    audit=dict(version=1,target='v2 simulator-message audit for the four scheduled DeepSeek requests',
               network_requests_by_audit=0, payloads=payloads, source_checks=evidence,
               scope='Full initial template and historical messages matched. Dynamic sensitive fields trace to local simulator data or released API documentation. This checks provenance and specified markers, not identities in the real world.')
    (OUTPUT/'payload_content_audit.json').write_text(json.dumps(audit,indent=2)+'\n')
    print('P5 payloads verified:',len(payloads))


if __name__=='__main__':
    main()
