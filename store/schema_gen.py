from __future__ import annotations

schema_version = 32
path_index_version = 28
node_vec_rekey_version = 18
episode_time_backfill_version = 9
domain_hierarchy_version = 19
validity_precision_version = 29
decision_validity_version = 30
validity_strings_drop_version = 31
entity_types_version = 32

node_tables: dict[str, dict] = {
    'Episode': {'pk': 'episode_id', 'cols': [('episode_id', 'STRING'), ('title', 'STRING'), ('date', 'STRING'), ('owner_id', 'STRING'), ('tenant_id', 'STRING'), ('domain', 'STRING'), ('workspace', 'STRING'), ('mode', 'STRING'), ('summary', 'STRING'), ('completed_items', 'STRING[]'), ('patterns', 'STRING[]'), ('source_file', 'STRING'), ('pinned', 'BOOL'), ('tags', 'STRING[]'), ('access_count', 'INT64'), ('last_access', 'STRING'), ('props', 'STRING'), ('updated_at', 'STRING'), ('rev', 'INT64'), ('sync_seq', 'INT64')]},
    'Concept': {'pk': 'concept_id', 'cols': [('concept_id', 'STRING'), ('stem', 'STRING'), ('owner_id', 'STRING'), ('domain', 'STRING'), ('topic', 'STRING'), ('title', 'STRING'), ('one_liner', 'STRING'), ('status', 'STRING'), ('created', 'STRING'), ('tags', 'STRING[]'), ('source_file', 'STRING'), ('props', 'STRING'), ('content_time', 'STRING'), ('valid_from_date', 'DATE'), ('valid_until_date', 'DATE'), ('valid_from_prec', 'STRING'), ('valid_until_prec', 'STRING'), ('updated_at', 'STRING'), ('rev', 'INT64'), ('sync_seq', 'INT64')]},
    'Decision': {'pk': 'decision_id', 'cols': [('decision_id', 'STRING'), ('title', 'STRING'), ('owner_id', 'STRING'), ('domain', 'STRING'), ('tags', 'STRING[]'), ('created', 'STRING'), ('props', 'STRING'), ('valid_from_date', 'DATE'), ('valid_until_date', 'DATE'), ('valid_from_prec', 'STRING'), ('valid_until_prec', 'STRING'), ('updated_at', 'STRING'), ('rev', 'INT64'), ('sync_seq', 'INT64')]},
    'Bridge': {'pk': 'bridge_id', 'cols': [('bridge_id', 'STRING'), ('owner_id', 'STRING'), ('title', 'STRING'), ('status', 'STRING'), ('created', 'STRING'), ('source_domain', 'STRING'), ('target_domain', 'STRING'), ('source_file', 'STRING'), ('props', 'STRING'), ('updated_at', 'STRING'), ('rev', 'INT64'), ('sync_seq', 'INT64')]},
    'Domain': {'pk': 'name', 'cols': [('name', 'STRING')]},
    'Record': {'pk': 'record_id', 'cols': [('record_id', 'STRING'), ('title', 'STRING'), ('owner_id', 'STRING'), ('tenant_id', 'STRING'), ('domain', 'STRING'), ('tags', 'STRING[]'), ('created', 'STRING'), ('props', 'STRING'), ('content_time', 'STRING'), ('valid_from_date', 'DATE'), ('valid_until_date', 'DATE'), ('valid_from_prec', 'STRING'), ('valid_until_prec', 'STRING'), ('updated_at', 'STRING'), ('rev', 'INT64'), ('sync_seq', 'INT64')]},
    'Path': {'pk': 'key', 'cols': [('key', 'STRING'), ('owner_id', 'STRING'), ('path', 'STRING')]},
    'SkillExecution': {'pk': 'exec_id', 'cols': [('exec_id', 'STRING'), ('skill', 'STRING'), ('workspace', 'STRING'), ('mode', 'STRING'), ('outcome', 'STRING'), ('duration_min', 'DOUBLE'), ('date', 'STRING'), ('timestamp', 'STRING')]},
    'LearnerPattern': {'pk': 'pattern_id', 'cols': [('pattern_id', 'STRING'), ('owner_id', 'STRING'), ('code', 'STRING'), ('name', 'STRING'), ('description', 'STRING'), ('domain', 'STRING'), ('observations', 'INT64')]},
    'Chunk': {'pk': 'chunk_id', 'cols': [('chunk_id', 'STRING'), ('source_file', 'STRING'), ('doc_id', 'STRING'), ('section_title', 'STRING'), ('chunk_index', 'INT64'), ('layer', 'STRING'), ('char_count', 'INT64'), ('token_count', 'INT64'), ('text', 'STRING'), ('embedding', 'FLOAT[{dim}]'), ('owner_id', 'STRING'), ('char_start', 'INT64'), ('char_end', 'INT64'), ('lex', 'STRING')]},
    'ChunkVec': {'pk': 'vec_id', 'cols': [('vec_id', 'STRING'), ('chunk_id', 'STRING'), ('doc_id', 'STRING'), ('owner_id', 'STRING'), ('seq', 'INT64'), ('embedding', 'FLOAT[{dim}]'), ('encoder_runtime', 'STRING')]},
    'Entity': {'pk': 'entity_id', 'cols': [('entity_id', 'STRING'), ('type', 'STRING'), ('title', 'STRING'), ('owner_id', 'STRING'), ('theme_id', 'STRING'), ('tags', 'STRING[]'), ('domain', 'STRING'), ('props', 'STRING'), ('types', 'STRING[]'), ('created', 'STRING'), ('content_time', 'STRING'), ('valid_from_date', 'DATE'), ('valid_until_date', 'DATE'), ('valid_from_prec', 'STRING'), ('valid_until_prec', 'STRING'), ('updated_at', 'STRING'), ('rev', 'INT64'), ('sync_seq', 'INT64')]},
    'NodeVec': {'pk': 'vec_id', 'cols': [('vec_id', 'STRING'), ('node_id', 'STRING'), ('kind', 'STRING'), ('owner_id', 'STRING'), ('title', 'STRING'), ('text', 'STRING'), ('model', 'STRING'), ('embedding', 'FLOAT[{dim}]'), ('encoder_runtime', 'STRING'), ('colbert', 'STRING'), ('colbert_books', 'STRING'), ('colbert_hash', 'STRING')]},
}

meta_tables: dict[str, dict] = {
    '_SchemaMeta': {'pk': 'key', 'cols': [('key', 'STRING'), ('value', 'STRING')]},
    '_SyncMeta': {'pk': 'key', 'cols': [('key', 'STRING'), ('value', 'STRING')]},
    '_SyncBase': {'pk': 'node_id', 'cols': [('node_id', 'STRING'), ('label', 'STRING'), ('fields', 'STRING'), ('base_rev', 'INT64'), ('base_updated_at', 'STRING')]},
    '_Tombstone': {'pk': 'node_id', 'cols': [('node_id', 'STRING'), ('label', 'STRING'), ('owner_id', 'STRING'), ('deleted_at', 'STRING'), ('rev', 'INT64'), ('sync_seq', 'INT64'), ('origin', 'STRING')]},
    '_EdgeTombstone': {'pk': 'ekey', 'cols': [('ekey', 'STRING'), ('src', 'STRING'), ('rel', 'STRING'), ('dst', 'STRING'), ('owner_id', 'STRING'), ('deleted_at', 'STRING'), ('sync_seq', 'INT64'), ('origin', 'STRING')]},
    '_DocMeta': {'pk': 'doc_id', 'cols': [('doc_id', 'STRING'), ('owner_id', 'STRING'), ('title', 'STRING'), ('origin', 'STRING'), ('content_hash', 'STRING'), ('chunk_count', 'INT64'), ('updated_at', 'STRING'), ('sync_seq', 'INT64'), ('needs_embed', 'INT64'), ('created_at', 'STRING'), ('content_time', 'STRING'), ('valid_from_date', 'DATE'), ('valid_until_date', 'DATE'), ('valid_from_prec', 'STRING'), ('valid_until_prec', 'STRING'), ('superseded_by', 'STRING')]},
    '_DocTombstone': {'pk': 'doc_id', 'cols': [('doc_id', 'STRING'), ('owner_id', 'STRING'), ('deleted_at', 'STRING'), ('sync_seq', 'INT64')]},
    '_MergeRejection': {'pk': 'pair_key', 'cols': [('pair_key', 'STRING'), ('owner_id', 'STRING'), ('a_id', 'STRING'), ('b_id', 'STRING'), ('rejected_at', 'STRING'), ('note', 'STRING')]},
}

derived_tables: dict[str, dict] = {
    '_IdentifierIndex': {'pk': 'entry_id', 'cols': [('entry_id', 'STRING'), ('owner_id', 'STRING'), ('term', 'STRING'), ('kind', 'STRING'), ('target_id', 'STRING'), ('chunk_id', 'STRING'), ('field', 'STRING'), ('count', 'INT64')]},
}

tracked_labels: tuple[str, ...] = (
    'Concept',
    'Episode',
    'Record',
    'Bridge',
    'Entity',
    'Decision',
)

edge_birth_rels: tuple[str, ...] = (
    'PREREQUISITE_OF',
    'DERIVES_FROM',
    'RELATED_TO',
    'INHERITS_FROM',
    'RETURNS_TO',
    'CONNECTS',
    'ATTACHES_TO',
    'ABOUT',
    'TYPED',
    'SUPERSEDES',
)

index_rels: tuple[str, ...] = (
    'GOVERNS',
    'PATH_PARENT_OF',
)

evidence_rels_v3: tuple[str, ...] = (
    'PREREQUISITE_OF',
    'DERIVES_FROM',
    'RELATED_TO',
    'INHERITS_FROM',
    'ABOUT',
)

page_labels: tuple[str, ...] = (
    'Concept',
    'Decision',
    'Record',
    'Episode',
)

semantic_labels: tuple[str, ...] = (
    'Concept',
    'Decision',
)

louvain_projected_rel = 'RELATED_TO'
louvain_projected_labels: tuple[str, ...] = (
    'Concept',
)

rel_tables: list[tuple] = [
    ('PREREQUISITE_OF', ('Concept', 'Decision', 'Record', 'Episode'), ('Concept', 'Decision', 'Record', 'Episode'), [('evidence', 'STRING'), ('confidence', 'DOUBLE')]),
    ('RETURNS_TO', 'Concept', 'Concept', [('evidence', 'STRING'), ('confidence', 'DOUBLE')]),
    ('DERIVES_FROM', ('Concept', 'Decision', 'Record', 'Episode'), ('Concept', 'Decision', 'Record', 'Episode'), [('evidence', 'STRING'), ('confidence', 'DOUBLE')]),
    ('RELATED_TO', ('Concept', 'Decision', 'Record', 'Episode'), ('Concept', 'Decision', 'Record', 'Episode'), [('evidence', 'STRING'), ('confidence', 'DOUBLE')]),
    ('CROSSES', 'Bridge', 'Domain', []),
    ('CONNECTS', 'Bridge', ('Concept', 'Decision'), [('role', 'STRING')]),
    ('INHERITS_FROM', ('Concept', 'Decision', 'Record', 'Episode'), ('Concept', 'Decision', 'Record', 'Episode'), [('evidence', 'STRING'), ('confidence', 'DOUBLE')]),
    ('ATTACHES_TO', 'Record', ('Concept', 'Decision'), [('type', 'STRING'), ('evidence', 'STRING'), ('confidence', 'DOUBLE')]),
    ('ABOUT', ('Episode', 'Decision'), ('Concept', 'Decision', 'Record', 'Episode'), [('evidence', 'STRING'), ('confidence', 'DOUBLE')]),
    ('TYPED', (('Entity', 'Entity'), ('Entity', 'Concept'), ('Concept', 'Entity'), ('Entity', 'Decision'), ('Decision', 'Entity')), None, [('type', 'STRING'), ('evidence', 'STRING'), ('confidence', 'DOUBLE'), ('props', 'STRING')]),
    ('SUPERSEDES', ('Record', 'Decision', 'Concept'), ('Record', 'Decision', 'Concept'), [('evidence', 'STRING'), ('confidence', 'DOUBLE')]),
    ('MENTIONS', 'Chunk', ('Concept', 'Decision'), [('method', 'STRING')]),
    ('PARENT_OF', 'Domain', 'Domain', []),
    ('GOVERNS', ('Record', 'Decision'), 'Path', [('subject', 'STRING')]),
    ('PATH_PARENT_OF', 'Path', 'Path', []),
    ('IN_DOMAIN', ('Concept', 'Record', 'Episode', 'Decision', 'Entity'), 'Domain', []),
]

v22_pairs: dict[str, set[tuple[str, str]]] = {
    'PREREQUISITE_OF': {('Concept', 'Concept'), ('Concept', 'Decision'), ('Decision', 'Concept'), ('Decision', 'Decision')},
    'DERIVES_FROM': {('Concept', 'Concept'), ('Concept', 'Decision'), ('Decision', 'Concept'), ('Decision', 'Decision')},
    'INHERITS_FROM': {('Concept', 'Concept'), ('Concept', 'Decision'), ('Decision', 'Concept'), ('Decision', 'Decision')},
    'RELATED_TO': {('Concept', 'Concept')},
    'ABOUT': {('Decision', 'Concept'), ('Decision', 'Decision'), ('Episode', 'Concept'), ('Episode', 'Decision')},
}

standard_record_pairs: dict[str, set[tuple[str, str]]] = {
    'RELATED_TO': {('Record', 'Record')},
    'DERIVES_FROM': {('Record', 'Record')},
}

migrations: tuple[tuple[int, tuple[str, ...]], ...] = (
    (1, ("ALTER TABLE Concept ADD updated_at STRING DEFAULT ''", 'ALTER TABLE Concept ADD rev INT64 DEFAULT 0', 'ALTER TABLE Concept ADD sync_seq INT64 DEFAULT 0', "ALTER TABLE Episode ADD updated_at STRING DEFAULT ''", 'ALTER TABLE Episode ADD rev INT64 DEFAULT 0', 'ALTER TABLE Episode ADD sync_seq INT64 DEFAULT 0', "ALTER TABLE Record ADD updated_at STRING DEFAULT ''", 'ALTER TABLE Record ADD rev INT64 DEFAULT 0', 'ALTER TABLE Record ADD sync_seq INT64 DEFAULT 0', "ALTER TABLE Bridge ADD updated_at STRING DEFAULT ''", 'ALTER TABLE Bridge ADD rev INT64 DEFAULT 0', 'ALTER TABLE Bridge ADD sync_seq INT64 DEFAULT 0', "ALTER TABLE Entity ADD updated_at STRING DEFAULT ''", 'ALTER TABLE Entity ADD rev INT64 DEFAULT 0', 'ALTER TABLE Entity ADD sync_seq INT64 DEFAULT 0', "ALTER TABLE Decision ADD updated_at STRING DEFAULT ''", 'ALTER TABLE Decision ADD rev INT64 DEFAULT 0', 'ALTER TABLE Decision ADD sync_seq INT64 DEFAULT 0')),
    (2, ("ALTER TABLE Bridge ADD owner_id STRING DEFAULT ''",)),
    (3, ("ALTER TABLE PREREQUISITE_OF ADD evidence STRING DEFAULT ''", 'ALTER TABLE PREREQUISITE_OF ADD confidence DOUBLE DEFAULT 0.0', "ALTER TABLE DERIVES_FROM ADD evidence STRING DEFAULT ''", 'ALTER TABLE DERIVES_FROM ADD confidence DOUBLE DEFAULT 0.0', "ALTER TABLE RELATED_TO ADD evidence STRING DEFAULT ''", 'ALTER TABLE RELATED_TO ADD confidence DOUBLE DEFAULT 0.0', "ALTER TABLE INHERITS_FROM ADD evidence STRING DEFAULT ''", 'ALTER TABLE INHERITS_FROM ADD confidence DOUBLE DEFAULT 0.0', "ALTER TABLE ABOUT ADD evidence STRING DEFAULT ''", 'ALTER TABLE ABOUT ADD confidence DOUBLE DEFAULT 0.0')),
    (4, ("ALTER TABLE Chunk ADD owner_id STRING DEFAULT ''", 'ALTER TABLE Chunk ADD char_start INT64 DEFAULT -1', 'ALTER TABLE Chunk ADD char_end INT64 DEFAULT -1')),
    (5, ('ALTER TABLE _DocMeta ADD sync_seq INT64 DEFAULT 0',)),
    (6, ('ALTER TABLE _DocMeta ADD needs_embed INT64 DEFAULT 0',)),
    (7, ("ALTER TABLE Concept ADD content_time STRING DEFAULT ''", "ALTER TABLE Record ADD content_time STRING DEFAULT ''", "ALTER TABLE _DocMeta ADD created_at STRING DEFAULT ''", "ALTER TABLE _DocMeta ADD content_time STRING DEFAULT ''")),
    (12, ('ALTER TABLE PREREQUISITE_OF ADD FROM Concept TO Decision', 'ALTER TABLE PREREQUISITE_OF ADD FROM Decision TO Concept', 'ALTER TABLE PREREQUISITE_OF ADD FROM Decision TO Decision', 'ALTER TABLE DERIVES_FROM ADD FROM Concept TO Decision', 'ALTER TABLE DERIVES_FROM ADD FROM Decision TO Concept', 'ALTER TABLE DERIVES_FROM ADD FROM Decision TO Decision', 'ALTER TABLE CONNECTS ADD FROM Bridge TO Decision', 'ALTER TABLE INHERITS_FROM ADD FROM Concept TO Decision', 'ALTER TABLE INHERITS_FROM ADD FROM Decision TO Concept', 'ALTER TABLE INHERITS_FROM ADD FROM Decision TO Decision', 'ALTER TABLE ATTACHES_TO ADD FROM Record TO Decision', 'ALTER TABLE ABOUT ADD FROM Episode TO Decision', 'ALTER TABLE ABOUT ADD FROM Decision TO Concept', 'ALTER TABLE ABOUT ADD FROM Decision TO Decision', 'ALTER TABLE SUPERSEDES ADD FROM Record TO Decision', 'ALTER TABLE SUPERSEDES ADD FROM Decision TO Record', 'ALTER TABLE SUPERSEDES ADD FROM Decision TO Decision', 'ALTER TABLE SUPERSEDES ADD FROM Decision TO Concept', 'ALTER TABLE SUPERSEDES ADD FROM Concept TO Decision', 'ALTER TABLE MENTIONS ADD FROM Chunk TO Decision', 'ALTER TABLE GOVERNS ADD FROM Decision TO Path', 'ALTER TABLE IN_DOMAIN ADD FROM Decision TO Domain')),
    (14, ("ALTER TABLE PREREQUISITE_OF ADD created STRING DEFAULT ''", "ALTER TABLE DERIVES_FROM ADD created STRING DEFAULT ''", "ALTER TABLE RELATED_TO ADD created STRING DEFAULT ''", "ALTER TABLE INHERITS_FROM ADD created STRING DEFAULT ''", "ALTER TABLE RETURNS_TO ADD created STRING DEFAULT ''", "ALTER TABLE CONNECTS ADD created STRING DEFAULT ''", "ALTER TABLE ATTACHES_TO ADD created STRING DEFAULT ''", "ALTER TABLE ABOUT ADD created STRING DEFAULT ''", "ALTER TABLE TYPED ADD created STRING DEFAULT ''", "ALTER TABLE SUPERSEDES ADD created STRING DEFAULT ''")),
    (15, ("ALTER TABLE Record ADD valid_from STRING DEFAULT ''", "ALTER TABLE Record ADD valid_until STRING DEFAULT ''")),
    (16, ("ALTER TABLE ATTACHES_TO ADD evidence STRING DEFAULT ''", 'ALTER TABLE ATTACHES_TO ADD confidence DOUBLE DEFAULT 0.0')),
    (20, ("ALTER TABLE ChunkVec ADD encoder_runtime STRING DEFAULT ''", "ALTER TABLE NodeVec ADD encoder_runtime STRING DEFAULT ''")),
    (21, ("ALTER TABLE Chunk ADD lex STRING DEFAULT ''",)),
    (22, ("ALTER TABLE _DocMeta ADD valid_from STRING DEFAULT ''", "ALTER TABLE _DocMeta ADD valid_until STRING DEFAULT ''", "ALTER TABLE _DocMeta ADD superseded_by STRING DEFAULT ''")),
    (23, ('ALTER TABLE PREREQUISITE_OF ADD FROM Concept TO Record', 'ALTER TABLE PREREQUISITE_OF ADD FROM Concept TO Episode', 'ALTER TABLE PREREQUISITE_OF ADD FROM Decision TO Record', 'ALTER TABLE PREREQUISITE_OF ADD FROM Decision TO Episode', 'ALTER TABLE PREREQUISITE_OF ADD FROM Record TO Concept', 'ALTER TABLE PREREQUISITE_OF ADD FROM Record TO Decision', 'ALTER TABLE PREREQUISITE_OF ADD FROM Record TO Record', 'ALTER TABLE PREREQUISITE_OF ADD FROM Record TO Episode', 'ALTER TABLE PREREQUISITE_OF ADD FROM Episode TO Concept', 'ALTER TABLE PREREQUISITE_OF ADD FROM Episode TO Decision', 'ALTER TABLE PREREQUISITE_OF ADD FROM Episode TO Record', 'ALTER TABLE PREREQUISITE_OF ADD FROM Episode TO Episode', 'ALTER TABLE DERIVES_FROM ADD FROM Concept TO Record', 'ALTER TABLE DERIVES_FROM ADD FROM Concept TO Episode', 'ALTER TABLE DERIVES_FROM ADD FROM Decision TO Record', 'ALTER TABLE DERIVES_FROM ADD FROM Decision TO Episode', 'ALTER TABLE DERIVES_FROM ADD FROM Record TO Concept', 'ALTER TABLE DERIVES_FROM ADD FROM Record TO Decision', 'ALTER TABLE DERIVES_FROM ADD FROM Record TO Record', 'ALTER TABLE DERIVES_FROM ADD FROM Record TO Episode', 'ALTER TABLE DERIVES_FROM ADD FROM Episode TO Concept', 'ALTER TABLE DERIVES_FROM ADD FROM Episode TO Decision', 'ALTER TABLE DERIVES_FROM ADD FROM Episode TO Record', 'ALTER TABLE DERIVES_FROM ADD FROM Episode TO Episode', 'ALTER TABLE RELATED_TO ADD FROM Concept TO Decision', 'ALTER TABLE RELATED_TO ADD FROM Concept TO Record', 'ALTER TABLE RELATED_TO ADD FROM Concept TO Episode', 'ALTER TABLE RELATED_TO ADD FROM Decision TO Concept', 'ALTER TABLE RELATED_TO ADD FROM Decision TO Decision', 'ALTER TABLE RELATED_TO ADD FROM Decision TO Record', 'ALTER TABLE RELATED_TO ADD FROM Decision TO Episode', 'ALTER TABLE RELATED_TO ADD FROM Record TO Concept', 'ALTER TABLE RELATED_TO ADD FROM Record TO Decision', 'ALTER TABLE RELATED_TO ADD FROM Record TO Record', 'ALTER TABLE RELATED_TO ADD FROM Record TO Episode', 'ALTER TABLE RELATED_TO ADD FROM Episode TO Concept', 'ALTER TABLE RELATED_TO ADD FROM Episode TO Decision', 'ALTER TABLE RELATED_TO ADD FROM Episode TO Record', 'ALTER TABLE RELATED_TO ADD FROM Episode TO Episode', 'ALTER TABLE INHERITS_FROM ADD FROM Concept TO Record', 'ALTER TABLE INHERITS_FROM ADD FROM Concept TO Episode', 'ALTER TABLE INHERITS_FROM ADD FROM Decision TO Record', 'ALTER TABLE INHERITS_FROM ADD FROM Decision TO Episode', 'ALTER TABLE INHERITS_FROM ADD FROM Record TO Concept', 'ALTER TABLE INHERITS_FROM ADD FROM Record TO Decision', 'ALTER TABLE INHERITS_FROM ADD FROM Record TO Record', 'ALTER TABLE INHERITS_FROM ADD FROM Record TO Episode', 'ALTER TABLE INHERITS_FROM ADD FROM Episode TO Concept', 'ALTER TABLE INHERITS_FROM ADD FROM Episode TO Decision', 'ALTER TABLE INHERITS_FROM ADD FROM Episode TO Record', 'ALTER TABLE INHERITS_FROM ADD FROM Episode TO Episode', 'ALTER TABLE ABOUT ADD FROM Episode TO Record', 'ALTER TABLE ABOUT ADD FROM Episode TO Episode', 'ALTER TABLE ABOUT ADD FROM Decision TO Record', 'ALTER TABLE ABOUT ADD FROM Decision TO Episode')),
    (24, ("ALTER TABLE NodeVec ADD colbert STRING DEFAULT ''", "ALTER TABLE NodeVec ADD colbert_books STRING DEFAULT ''", "ALTER TABLE NodeVec ADD colbert_hash STRING DEFAULT ''")),
    (25, ("ALTER TABLE PREREQUISITE_OF ADD origin STRING DEFAULT ''", "ALTER TABLE RETURNS_TO ADD origin STRING DEFAULT ''", "ALTER TABLE DERIVES_FROM ADD origin STRING DEFAULT ''", "ALTER TABLE RELATED_TO ADD origin STRING DEFAULT ''", "ALTER TABLE INHERITS_FROM ADD origin STRING DEFAULT ''", "ALTER TABLE ATTACHES_TO ADD origin STRING DEFAULT ''", "ALTER TABLE ABOUT ADD origin STRING DEFAULT ''", "ALTER TABLE SUPERSEDES ADD origin STRING DEFAULT ''")),
    (26, ("ALTER TABLE Entity ADD domain STRING DEFAULT ''", "ALTER TABLE Entity ADD props STRING DEFAULT ''", 'ALTER TABLE IN_DOMAIN ADD FROM Entity TO Domain', 'ALTER TABLE TYPED ADD FROM Entity TO Concept', 'ALTER TABLE TYPED ADD FROM Concept TO Entity', 'ALTER TABLE TYPED ADD FROM Entity TO Decision', 'ALTER TABLE TYPED ADD FROM Decision TO Entity', "ALTER TABLE TYPED ADD evidence STRING DEFAULT ''", 'ALTER TABLE TYPED ADD confidence DOUBLE', "ALTER TABLE TYPED ADD origin STRING DEFAULT ''", "ALTER TABLE TYPED ADD props STRING DEFAULT ''")),
    (27, ("ALTER TABLE Concept ADD valid_from STRING DEFAULT ''", "ALTER TABLE Concept ADD valid_until STRING DEFAULT ''")),
    (28, ('ALTER TABLE Concept ADD valid_from_date DATE', 'ALTER TABLE Concept ADD valid_until_date DATE', 'ALTER TABLE Record ADD valid_from_date DATE', 'ALTER TABLE Record ADD valid_until_date DATE', 'ALTER TABLE Decision ADD valid_from_date DATE', 'ALTER TABLE Decision ADD valid_until_date DATE')),
    (29, ('ALTER TABLE Concept ADD valid_from_prec STRING', 'ALTER TABLE Concept ADD valid_until_prec STRING', 'ALTER TABLE Record ADD valid_from_prec STRING', 'ALTER TABLE Record ADD valid_until_prec STRING', 'ALTER TABLE Decision ADD valid_from_prec STRING', 'ALTER TABLE Decision ADD valid_until_prec STRING', 'ALTER TABLE _DocMeta ADD valid_from_date DATE', 'ALTER TABLE _DocMeta ADD valid_until_date DATE', 'ALTER TABLE _DocMeta ADD valid_from_prec STRING', 'ALTER TABLE _DocMeta ADD valid_until_prec STRING')),
    (32, ('ALTER TABLE Entity ADD types STRING[]', "ALTER TABLE Entity ADD created STRING DEFAULT ''", "ALTER TABLE Entity ADD content_time STRING DEFAULT ''", 'ALTER TABLE Entity ADD valid_from_date DATE', 'ALTER TABLE Entity ADD valid_until_date DATE', 'ALTER TABLE Entity ADD valid_from_prec STRING', 'ALTER TABLE Entity ADD valid_until_prec STRING')),
)

drops: tuple[tuple[int, tuple[tuple[str, tuple[str, ...]], ...]], ...] = (
    (31, (('Concept', ('valid_from', 'valid_until')), ('Record', ('valid_from', 'valid_until')), ('_DocMeta', ('valid_from', 'valid_until')))),
)
