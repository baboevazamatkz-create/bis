"""Conservative sentence checks. A quotation is evidence of wording, not of legal truth."""
import re

from bis.agents.base import citation_refs

BOUNDARY = re.compile(r'\n+|(?<=[.!?;])\s+(?!\[\d)')


def sentences(text):
    # Bind trailing references to the preceding sentence before splitting.
    text = re.sub(r'([.!?])\s*(\[\d+(?:[,; ]+\d+)*\])', r' \2\1', text)
    return [part.strip() for part in BOUNDARY.split(text) if part.strip()]


def normalize(text):
    return ' '.join(text.split()).strip(' .;«»"').casefold()


def model_reviews(text, citations, proposals):
    claims = sentences(text)
    result = {}
    if not isinstance(proposals, list):
        return result
    for item in proposals:
        if not isinstance(item, dict) or item.get('verdict') not in ('supports', 'contradicts', 'unclear'):
            continue
        index, ref, quote = item.get('index'), item.get('ref'), item.get('quote')
        if type(index) is not int or not 1 <= index <= len(claims):
            continue
        if type(ref) is not int or not 1 <= ref <= len(citations):
            continue
        if not isinstance(quote, str) or not 8 <= len(quote.strip()) <= 1200:
            continue
        claim = claims[index - 1]
        if ref not in citation_refs(claim) or quote not in (citations[ref-1].get('content') or '')[:1200]:
            continue
        result.setdefault(claim, []).append((ref, quote, item['verdict']))
    return result


def check_claims(text, citations, reviews=None):
    indexed = {}
    by_ref = {}
    inactive = set()
    for index, source in enumerate(citations, 1):
        index = source.get('reference_number', index)
        by_ref[index] = source
        if source.get('status') in ('replaced', 'cancelled', 'rejected', 'unknown', 'archived', 'revoked', 'expired'):
            inactive.add(index)
            continue
        for quote in sentences(source.get('content') or ''):
            indexed.setdefault(normalize(quote), []).append((index, quote))
    result = []
    for claim in sentences(text):
        refs = sorted(citation_refs(claim))
        plain = re.sub(r'\[\d+(?:[,; ]+\d+)*\]', '', claim)
        exact = [(i, quote) for i, quote in indexed.get(normalize(plain), []) if not refs or i in refs]
        invalid = any(i < 1 or i not in by_ref or i in inactive for i in refs)
        row = {'text': claim, 'refs': refs, 'status': 'invalid_reference' if invalid else 'review'}
        if exact and not invalid:
            i, quote = exact[0]
            source = by_ref[i]
            row.update(status='quoted', refs=[i] if i > 0 else [], quote=quote, title=source.get('title'),
                       page=source.get('page'), document_id=source.get('document_id'),
                       version=source.get('library_version_id'), chunk_id=source.get('chunk_id'))
        elif refs and not invalid:
            numbers = set(re.findall(r'\d+(?:[.,]\d+)*', plain))
            available = ' '.join(by_ref[i].get('content') or '' for i in refs)
            missing = numbers - set(re.findall(r'\d+(?:[.,]\d+)*', available))
            if missing:
                row.update(status='number_mismatch', missing=sorted(missing))
        for ref, snippet, verdict in (reviews or {}).get(claim, []):
            if invalid or ref not in by_ref or snippet not in (by_ref[ref].get('content') or ''):
                continue
            source = by_ref[ref]
            row.setdefault('interpretations', []).append({'ref': ref, 'quote': snippet,
                'title': source.get('title'), 'page': source.get('page'), 'verdict': verdict})
            if verdict == 'contradicts':
                row['status'] = 'conflict'
        result.append(row)
    return result


def draft_excerpts(data):
    excerpts = []
    for entry in (data.get('source_discovery') or {}).get('documents', []):
        doc = entry.get('document') or {}
        fragments = list(doc.get('found') or [])
        if doc.get('text'):
            fragments.extend({**source, 'text': doc['text'][source.get('start', 0):source.get('end')]}
                             for source in doc.get('sources') or [{}])
        for fragment in fragments:
            if fragment.get('text'):
                excerpts.append({'content': fragment['text'], 'page': fragment.get('page'),
                    'reference_number': fragment.get('n') or -len(excerpts)-1,
                    'document_id': doc.get('id'), 'title': doc.get('title'),
                    'library_version_id': doc.get('library_version_id') or doc.get('source_sha256')})
    return excerpts


def draft_checks(data):
    excerpts = draft_excerpts(data)
    rows = []
    for field in ('subject', 'body', 'works', 'materials', 'project_docs', 'executive_docs', 'norms',
                  'additional_info', 'next_works', 'attachments', 'work_start', 'work_end', 'fields'):
        values = data.get(field)
        if not values:
            continue
        if isinstance(values, dict):
            values = list(values.values())
        text = '\n'.join(map(str, values)) if isinstance(values, list) else str(values)
        rows.extend({**row, 'field': field} for row in check_claims(text, excerpts))
    return rows
