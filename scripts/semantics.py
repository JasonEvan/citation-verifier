"""Deterministic semantic consistency checks and independent-review triggers.

These checks are deliberately conservative: they do not establish entailment. Risk
reasons identify cases requiring a second review, not proof of an error.
"""
import re
from decimal import Decimal

from evidence import _NUMBER, _value


_CAUSAL = re.compile(r'\b(?:caus(?:e[ds]?|ing|al(?:ly)?)|leads? to|led to|results? in|resulted in|'
                     r'brings? about|brought about|induces?|induced|prevents?|prevented|'
                     r'drives?|driven)\b|'
                     r'\b(?:treatment|intervention|therapy|drug|vaccine|exposure|program|programme)'
                     r'\s+(?:significantly\s+)?(?:increases?|increased|decreases?|decreased|'
                     r'reduces?|reduced|improves?|improved|raises?|raised|lowers?|lowered)\b', re.I)
_SIGNIFICANT = re.compile(r'\b(?:statistically\s+)?significant(?:ly)?\b', re.I)
_NEGATIVE_SIGNIFICANCE = re.compile(
    r'\b(?:not|no|non[- ]|in|un)\s*(?:statistically\s+)?significant(?:ly)?\b|'
    r'\b(?:did not|failed to)\s+(?:reach|achieve)\s+(?:statistical\s+)?significance\b', re.I)
_POINT = re.compile(r'\bpercentage[ -]points?\b', re.I)
_RELATIVE = re.compile(r'\brelative(?:ly)?\b', re.I)
_RATIO = re.compile(r'(?<![\w.])(\d[\d,]*(?:\.\d+)?)\s*(?:/|out of)\s*(\d[\d,]*(?:\.\d+)?)(?![\w.])', re.I)


def _numbers(text):
    """Return normalized values with percentage and percentage-point units."""
    values = []
    for match in _NUMBER.finditer(text):
        value = _value(match)
        if value is None:
            continue
        number, percent = value
        before, after = text[:match.start()], text[match.end():]
        # Exclude common year and model/version labels, but retain explicit units.
        if not percent and not _POINT.match(after.lstrip()):
            if (number == number.to_integral_value() and Decimal(1900) <= number <= Decimal(2099)
                    and re.search(r'(?:\b(?:in|during|since|until|before|after)\s+|\()\s*$', before, re.I)
                    and not re.match(r'\s+(?:patients|participants|people|subjects|samples|images)\b', after, re.I)):
                continue
            if re.search(r'\b(?:model|version|figure|fig|table|section|chapter|study|experiment)\s*[-#:]?\s*$', before, re.I):
                continue
        unit = 'percent' if percent else 'point' if _POINT.match(after.lstrip()) else 'number'
        values.append((number, unit))
    return values


def _ratios(text):
    return {(Decimal(a.replace(',', '')), Decimal(b.replace(',', '')))
            for a, b in _RATIO.findall(text)}


def _significance(text):
    stripped, negatives = _NEGATIVE_SIGNIFICANCE.subn(' ', text)
    return bool(_SIGNIFICANT.search(stripped)), bool(negatives)


def _transitions(text):
    # Do not allow the same two percentages to justify a reversed baseline.
    spans = re.findall(r'\bfrom\s+([+−\-\d.,%]+)\s+to\s+([+−\-\d.,%]+)', text, re.I)
    return {tuple(_numbers(start + ' to ' + end)) for start, end in spans}


_P_BOUND = re.compile(r'\bp\s*(<=|>=|[<>=≤≥])\s*(\d*\.?\d+(?:e[+-]?\d+)?)', re.I)


def _bounds(text):
    return {(op.replace('≤', '<=').replace('≥', '>='), Decimal(value))
            for op, value in _P_BOUND.findall(text)}


def _check_quantities(text, evidence, label):
    numbers = _numbers(text)
    quoted = set(_numbers(evidence))
    if not set(numbers) <= quoted:
        raise ValueError(f'{label} contains numbers absent from the relevant evidence')
    bounds = _bounds(text)
    if bounds and not bounds <= _bounds(evidence):
        raise ValueError(f'{label} has an unverified p-value comparison')
    if not _ratios(text) <= _ratios(evidence):
        raise ValueError(f'{label} has an unsupported numerator or denominator')
    if numbers and _RELATIVE.search(text) and not _RELATIVE.search(evidence):
        raise ValueError(f'{label} lacks evidence for a relative quantity')
    transitions = _transitions(evidence)
    for pair in _transitions(text):
        if len(pair) == 2 and pair not in transitions and pair[::-1] in transitions:
            raise ValueError(f'{label} reverses the baseline and endpoint')
    positive, negative = _significance(text)
    source_positive, source_negative = _significance(evidence)
    if (positive and source_negative and not source_positive) or (negative and source_positive and not source_negative):
        raise ValueError(f'{label} conflicts with reported significance')


def evaluate(claim: dict, assessment: dict, source: dict) -> list[str]:
    """Check an anchored assessment and return stable second-review reasons.

    Raises ValueError for a detected inconsistency; a returned empty list only
    means that these deterministic triggers found no independent-review need.
    """
    checks = assessment['checks']
    verdict = assessment['verdict']
    text = claim['atomic']
    evidence = assessment['evidence']
    supports = ' '.join(item['quote'] for item in evidence if item['relation'] == 'supports')
    quotes = ' '.join(item['quote'] for item in evidence)
    claim_numbers = _numbers(text)
    if verdict == 'UNVERIFIABLE' and not evidence and source['access'] != 'FULL_TEXT':
        if assessment['revision']:
            raise ValueError('No evidence for a proposed revision')
        return []

    if verdict == 'SUPPORTED':
        if checks['scope'] != 'EXACT':
            raise ValueError('SUPPORTED requires exact scope')
        if checks['causality'] == 'UNCLEAR' or (_CAUSAL.search(text) and checks['causality'] != 'CAUSAL_DESIGN'):
            raise ValueError('SUPPORTED cannot turn association or unclear evidence into causation')
        if checks['attribution'] in ('SECONDARY_AS_PRIMARY', 'UNCLEAR'):
            raise ValueError('SUPPORTED requires clear attribution')
        if checks['counterevidence'] in ('UNRESOLVED', 'NOT_CHECKED'):
            raise ValueError('SUPPORTED requires checked and resolved counterevidence')
        _check_quantities(text, supports, 'SUPPORTED claim')

    revision = assessment['revision']
    if revision:
        if not quotes:
            raise ValueError('No evidence for a proposed revision')
        _check_quantities(revision, quotes, 'Revision')
        if _CAUSAL.search(revision) and not (
                checks['causality'] == 'CAUSAL_DESIGN' and _CAUSAL.search(quotes)):
            raise ValueError('Revision introduces an unevidenced causal claim')

    reasons = []
    if verdict == 'SUPPORTED':
        statement = claim.get('statement', '')
        # A detached clause can lose the antecedent or silently select one statistic.
        if (';' in statement or re.search(r'\b(?:whereas|respectively)\b', statement, re.I)
                or re.match(r'(?:it|its|they|their|these|those|this|that|there)\b', text.strip(), re.I)):
            reasons.append('CITATION_SCOPE')
        if re.search(r"\b(?:authors?|researchers?|investigators?|cited (?:study|paper))\b", text, re.I):
            reasons.append('AUTHOR_ATTRIBUTION')
    if claim_numbers:
        reasons.append('QUANTITATIVE_CLAIM')
    if checks['causality'] == 'CAUSAL_DESIGN' or _CAUSAL.search(text):
        reasons.append('CAUSAL_CLAIM')
    if checks['high_risk']:
        reasons.append('HIGH_RISK')
    if verdict in ('UNSUPPORTED', 'CONTRADICTED', 'AMBIGUOUS', 'MISATTRIBUTED'):
        reasons.append('ADVERSE_OR_AMBIGUOUS_VERDICT')
    if checks['counterevidence'] in ('UNRESOLVED', 'NOT_CHECKED', 'RECONCILED') or any(
            item['relation'] == 'contradicts' for item in evidence):
        reasons.append('CONFLICT_OR_UNCHECKED_COUNTEREVIDENCE')
    if checks['scope'] == 'UNCLEAR' or checks['causality'] == 'UNCLEAR' or checks['attribution'] == 'UNCLEAR':
        reasons.append('UNCLEAR_CHECK')
    if checks['attribution'] == 'SECONDARY_AS_PRIMARY':
        reasons.append('SECONDARY_AS_PRIMARY')
    if assessment['human_review']:
        reasons.append('HUMAN_REVIEW_REQUESTED')
    resolution = source.get('resolution', {})
    if resolution.get('notices') or resolution.get('notice_status') == 'FOUND':
        reasons.append('SOURCE_NOTICE')
    if resolution.get('notice_status') in ('NOT_CHECKED', 'UNAVAILABLE'):
        reasons.append('NOTICE_CHECK_INCOMPLETE')
    return reasons
