from __future__ import annotations

NODE_MAP: dict[str, tuple[str, str]] = {
    'record': ('Record', 'record_id'),
    'concept': ('Concept', 'concept_id'),
    'domain': ('Domain', 'name'),
    'bridge': ('Bridge', 'bridge_id'),
    'episode': ('Episode', 'episode_id'),
    'decision': ('Decision', 'decision_id'),
}

CC_EDGES: dict[str, str] = {
    'relates_to': 'RELATED_TO',
    'prerequisite_of': 'PREREQUISITE_OF',
    'derives_from': 'DERIVES_FROM',
    'inherits_from': 'INHERITS_FROM',
    'returns_to': 'RETURNS_TO',
}

EC_EDGES: dict[str, str] = {
    'about': 'ABOUT',
}

SUPERSEDES_EDGE = 'supersedes'
SUPERSEDES_REL = 'SUPERSEDES'
SUPERSEDES_KINDS: tuple[str, ...] = (
    'record',
    'decision',
    'concept',
)

OWNER_SCOPED_LABELS: tuple[str, ...] = (
    'Record',
    'Concept',
    'Episode',
    'Bridge',
    'Entity',
    'Decision',
)

KEPT_FIELDS: dict[str, frozenset[str]] = {
    'Concept': frozenset(('content_time', 'domain', 'one_liner', 'props', 'tags', 'title', 'valid_from', 'valid_until')),
    'Record': frozenset(('content_time', 'domain', 'props', 'tags', 'title', 'valid_from', 'valid_until')),
    'Decision': frozenset(('domain', 'props', 'tags', 'title')),
    'Episode': frozenset(('date', 'domain', 'props', 'summary', 'tags', 'title')),
    'Bridge': frozenset(('props', 'title')),
    'Domain': frozenset(()),
    'Entity': frozenset(('content_time', 'domain', 'props', 'tags', 'title', 'types', 'valid_from', 'valid_until')),
}

CONTRACT_FIELDS: frozenset[str] = frozenset(('content_time', 'date', 'domain', 'one_liner', 'props', 'summary', 'tags', 'title', 'types', 'valid_from', 'valid_until'))

INTERVAL_FIELDS: dict[str, tuple[str, str]] = {
    'record': ('valid_from', 'valid_until'),
    'concept': ('valid_from', 'valid_until'),
    'decision': ('props.valid_from', 'props.valid_until'),
    'entity': ('valid_from', 'valid_until'),
}

NODE_FIELD_SPECS: dict[str, tuple[tuple[str, ...], ...]] = {
    'Concept': (('title', 'sync'), ('domain', 'sync'), ('tags', 'sync'), ('props', 'sync'), ('topic',), ('one_liner', 'late'), ('status',), ('stem',), ('content_time', 'sync'), ('valid_from', 'late'), ('valid_until', 'late')),
    'Episode': (('title', 'sync'), ('date', 'sync'), ('domain', 'sync'), ('summary', 'sync'), ('tags', 'sync'), ('pinned',), ('props', 'late')),
    'Record': (('title', 'sync'), ('domain', 'sync'), ('tags', 'sync'), ('props', 'sync'), ('content_time', 'sync'), ('valid_from', 'sync'), ('valid_until', 'sync')),
    'Bridge': (('title',), ('status',), ('source_domain',), ('target_domain',), ('props',)),
    'Entity': (('type',), ('types',), ('title',), ('tags',), ('domain',), ('props',), ('theme_id',), ('content_time',), ('valid_from',), ('valid_until',)),
    'Decision': (('title', 'sync'), ('domain', 'sync'), ('tags', 'sync'), ('props', 'sync')),
}

AXIOM_RELATIONS: dict[str, dict[str, object]] = {
    'RELATED_TO': {'symmetric': True},
    'SUPERSEDES': {'asymmetric': True, 'irreflexive': True},
    'PARENT_OF': {'irreflexive': True, 'at_most_one': 'parent', 'sub_relation_of': 'DOMAIN_ANCESTOR_OF'},
    'PATH_PARENT_OF': {'irreflexive': True, 'at_most_one': 'parent', 'sub_relation_of': 'PATH_ANCESTOR_OF'},
    'DOMAIN_ANCESTOR_OF': {'transitive': True, 'derived': True},
    'PATH_ANCESTOR_OF': {'transitive': True, 'derived': True},
}

AXIOM_EDGE_ENDS: dict[str, tuple[tuple[str, str], ...]] = {
    'RELATED_TO': (('Concept', 'Concept'), ('Concept', 'Decision'), ('Concept', 'Record'), ('Concept', 'Episode'), ('Decision', 'Concept'), ('Decision', 'Decision'), ('Decision', 'Record'), ('Decision', 'Episode'), ('Record', 'Concept'), ('Record', 'Decision'), ('Record', 'Record'), ('Record', 'Episode'), ('Episode', 'Concept'), ('Episode', 'Decision'), ('Episode', 'Record'), ('Episode', 'Episode')),
    'SUPERSEDES': (('Record', 'Record'), ('Record', 'Decision'), ('Record', 'Concept'), ('Decision', 'Record'), ('Decision', 'Decision'), ('Decision', 'Concept'), ('Concept', 'Record'), ('Concept', 'Decision'), ('Concept', 'Concept')),
    'PARENT_OF': (('Domain', 'Domain'),),
    'PATH_PARENT_OF': (('Path', 'Path'),),
}

AXIOM_LABELS: dict[str, tuple[str, bool]] = {
    'Concept': ('concept_id', True),
    'Decision': ('decision_id', True),
    'Domain': ('name', False),
    'Episode': ('episode_id', True),
    'Path': ('key', True),
    'Record': ('record_id', True),
}
