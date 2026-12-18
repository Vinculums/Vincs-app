from __future__ import annotations

HISTORY = {'generations': [{'builds': ['0fb7efb1',
                             '736edc05',
                             'aae77247',
                             'd7ff1c5b',
                             '50fc56a7',
                             'migrated-0fb7efb1',
                             'migrated-736edc05',
                             'migrated-aae77247',
                             'migrated-d7ff1c5b',
                             'migrated-50fc56a7'],
                  'commits': ['0fb7efb1', '736edc05', 'aae77247', 'd7ff1c5b', '50fc56a7'],
                  'id': 'first-pack',
                  'name': 'the first Default Agents pack of 2026-09-05',
                  'shipped': '2026-09-05'},
                 {'builds': ['2a6d82ec', 'fd210056'],
                  'commits': ['2a6d82ec', 'fd210056'],
                  'id': 'pack-2026-11-04',
                  'name': 'the Default Agents pack of 2026-11-04',
                  'shipped': '2026-11-04'},
                 {'builds': ['49c831f6'],
                  'commits': ['49c831f6'],
                  'id': 'v2',
                  'name': 'the Default Agents pack of 2026-11-27',
                  'shipped': '2026-11-27'},
                 {'builds': ['neutral-contract'],
                  'commits': ['neutral-contract'],
                  'id': 'neutral',
                  'name': 'the Default Agents pack of 2026-12-02',
                  'shipped': '2026-12-02'}],
 'nodes': {'concept:agent-checker': {'one_liner': [{'builds': ['2a6d82ec',
                                                               'fd210056',
                                                               '49c831f6',
                                                               'neutral-contract'],
                                                    'in': ['pack-2026-11-04', 'v2', 'neutral'],
                                                    'value': "Check finished work without the Maker's "
                                                             'context: read the result and its acceptance '
                                                             'criteria, run the checks, read the change '
                                                             'adversarially, and return a verdict that names '
                                                             'every failing check. Read and run; never edit; '
                                                             'failures go back to the Maker.'}],
                                     'props': {'capabilities': [{'builds': ['2a6d82ec',
                                                                            'fd210056',
                                                                            '49c831f6'],
                                                                 'in': ['pack-2026-11-04', 'v2'],
                                                                 'value': {'deny': ['fs.write',
                                                                                    'github.pr.merge']}},
                                                                {'builds': ['neutral-contract'],
                                                                 'in': ['neutral'],
                                                                 'value': {'deny': ['fs.write',
                                                                                    'github.pr.merge',
                                                                                    'agent.delegate']}}],
                                               'disallowed_tools': [{'builds': ['2a6d82ec',
                                                                                'fd210056',
                                                                                '49c831f6'],
                                                                     'in': ['pack-2026-11-04', 'v2'],
                                                                     'value': ['Edit',
                                                                               'Write',
                                                                               'NotebookEdit',
                                                                               'Agent']},
                                                                    {'absent': True,
                                                                     'builds': ['neutral-contract'],
                                                                     'in': ['neutral']}],
                                               'gates': [{'builds': ['2a6d82ec',
                                                                     'fd210056',
                                                                     '49c831f6',
                                                                     'neutral-contract'],
                                                          'in': ['pack-2026-11-04', 'v2', 'neutral'],
                                                          'value': [{'check': {'type': 'person_only'},
                                                                     'id': 'person_only',
                                                                     'on_fail': 'interrupt'},
                                                                    {'check': {'type': 'side_effect_evidence'},
                                                                     'id': 'side_effect_evidence',
                                                                     'on_fail': 'block'},
                                                                    {'check': {'type': 'handoff_manifest'},
                                                                     'id': 'handoff_manifest',
                                                                     'on_fail': 'block'}]}],
                                               'mission': [{'builds': ['2a6d82ec',
                                                                       'fd210056',
                                                                       '49c831f6',
                                                                       'neutral-contract'],
                                                            'in': ['pack-2026-11-04', 'v2', 'neutral'],
                                                            'value': 'Check finished work without the '
                                                                     "Maker's context: read the result and "
                                                                     'its acceptance criteria, run the '
                                                                     'checks, read the change adversarially, '
                                                                     'and return a verdict that names every '
                                                                     'failing check. Read and run; never '
                                                                     'edit; failures go back to the Maker.'}],
                                               'never': [{'builds': ['2a6d82ec',
                                                                     'fd210056',
                                                                     '49c831f6',
                                                                     'neutral-contract'],
                                                          'in': ['pack-2026-11-04', 'v2', 'neutral'],
                                                          'value': ['edit any node, document or file',
                                                                    'merge',
                                                                    'check work it produced or watched being '
                                                                    'produced',
                                                                    'soften or skip a failing check to make '
                                                                    'a verdict pass']}],
                                               'never_checks': [{'builds': ['2a6d82ec',
                                                                            'fd210056',
                                                                            '49c831f6',
                                                                            'neutral-contract'],
                                                                 'in': ['pack-2026-11-04', 'v2', 'neutral'],
                                                                 'value': [{'actions': ['edit', 'merge'],
                                                                            'type': 'forbidden_actions'}]}],
                                               'paths': [{'builds': ['2a6d82ec',
                                                                     'fd210056',
                                                                     '49c831f6',
                                                                     'neutral-contract'],
                                                          'in': ['pack-2026-11-04', 'v2', 'neutral'],
                                                          'value': []}],
                                               'person_only': [{'builds': ['2a6d82ec',
                                                                           'fd210056',
                                                                           '49c831f6',
                                                                           'neutral-contract'],
                                                                'in': ['pack-2026-11-04', 'v2', 'neutral'],
                                                                'value': [{'action': 'merge',
                                                                           'reason': 'merging a change'},
                                                                          {'action': 'accept_risk',
                                                                           'reason': 'accepting a risk the '
                                                                                     'check found'},
                                                                          {'action': 'override_failed_check',
                                                                           'reason': 'overriding a failed '
                                                                                     'check'}]}],
                                               'procedures': [{'builds': ['2a6d82ec',
                                                                          'fd210056',
                                                                          '49c831f6',
                                                                          'neutral-contract'],
                                                               'in': ['pack-2026-11-04', 'v2', 'neutral'],
                                                               'value': ['concept:procedure-review-claims']}],
                                               'reads': [{'builds': ['2a6d82ec',
                                                                     'fd210056',
                                                                     '49c831f6',
                                                                     'neutral-contract'],
                                                          'in': ['pack-2026-11-04', 'v2', 'neutral'],
                                                          'value': []}],
                                               'repos': [{'builds': ['2a6d82ec',
                                                                     'fd210056',
                                                                     '49c831f6',
                                                                     'neutral-contract'],
                                                          'in': ['pack-2026-11-04', 'v2', 'neutral'],
                                                          'value': []}],
                                               'rung': [{'builds': ['2a6d82ec',
                                                                    'fd210056',
                                                                    '49c831f6',
                                                                    'neutral-contract'],
                                                         'in': ['pack-2026-11-04', 'v2', 'neutral'],
                                                         'value': 'fast'}],
                                               'starter': [{'absent': True,
                                                            'builds': ['2a6d82ec'],
                                                            'in': ['pack-2026-11-04']},
                                                           {'builds': ['fd210056',
                                                                       '49c831f6',
                                                                       'neutral-contract'],
                                                            'in': ['pack-2026-11-04', 'v2', 'neutral'],
                                                            'value': True}],
                                               'tier': [{'builds': ['2a6d82ec',
                                                                    'fd210056',
                                                                    '49c831f6',
                                                                    'neutral-contract'],
                                                         'in': ['pack-2026-11-04', 'v2', 'neutral'],
                                                         'value': 'verify'}],
                                               'tool_note': [{'builds': ['2a6d82ec', 'fd210056'],
                                                              'in': ['pack-2026-11-04'],
                                                              'value': 'Start with a fresh context: the '
                                                                       "Maker's claims are not evidence. "
                                                                       'Read your own node, then the '
                                                                       'procedure named for the check '
                                                                       '(concept:procedure-review-claims by '
                                                                       'default). End with one verdict: '
                                                                       'pass, fail or blocked, and the '
                                                                       'failing checks with where each was '
                                                                       'observed.'},
                                                             {'builds': ['49c831f6', 'neutral-contract'],
                                                              'in': ['v2', 'neutral'],
                                                              'value': 'Start with a fresh context: the '
                                                                       "Maker's claims are not evidence. "
                                                                       'Read your own node, then the '
                                                                       'procedure named for the check '
                                                                       '(concept:procedure-review-claims by '
                                                                       'default). End with one verdict: '
                                                                       'pass, fail or blocked, and the '
                                                                       'failing checks with where each was '
                                                                       'observed. Hand the verdict to '
                                                                       'whoever writes the record; do not '
                                                                       'write it yourself.'}],
                                               'writes_graph': [{'builds': ['2a6d82ec', 'fd210056'],
                                                                 'in': ['pack-2026-11-04'],
                                                                 'value': ['record']},
                                                                {'builds': ['49c831f6', 'neutral-contract'],
                                                                 'in': ['v2', 'neutral'],
                                                                 'value': []}]},
                                     'tags': [{'builds': ['2a6d82ec',
                                                          'fd210056',
                                                          '49c831f6',
                                                          'neutral-contract'],
                                               'in': ['pack-2026-11-04', 'v2', 'neutral'],
                                               'value': ['agent', 'verify', 'role']}],
                                     'title': [{'builds': ['2a6d82ec',
                                                           'fd210056',
                                                           '49c831f6',
                                                           'neutral-contract'],
                                                'in': ['pack-2026-11-04', 'v2', 'neutral'],
                                                'value': 'Checker'}]},
           'concept:agent-curator': {'one_liner': [{'builds': ['0fb7efb1',
                                                               '736edc05',
                                                               'aae77247',
                                                               'd7ff1c5b',
                                                               '50fc56a7',
                                                               'migrated-0fb7efb1',
                                                               'migrated-736edc05',
                                                               'migrated-aae77247',
                                                               'migrated-d7ff1c5b',
                                                               'migrated-50fc56a7'],
                                                    'in': ['first-pack'],
                                                    'value': 'Take documents in: store the source with '
                                                             'vinc_doc_put, preview extraction, link '
                                                             'mentions, and propose one topic per document.'},
                                                   {'builds': ['49c831f6', 'neutral-contract'],
                                                    'in': ['v2', 'neutral'],
                                                    'value': 'Write the record region of a report into the '
                                                             'graph so that it matches GRAPH.md and the '
                                                             'procedure record-in-the-graph, then read it '
                                                             'back.'}],
                                     'props': {'capabilities': [{'absent': True,
                                                                 'builds': ['0fb7efb1',
                                                                            '736edc05',
                                                                            'aae77247',
                                                                            'd7ff1c5b',
                                                                            '50fc56a7'],
                                                                 'in': ['first-pack']},
                                                                {'builds': ['migrated-0fb7efb1',
                                                                            'migrated-736edc05',
                                                                            'migrated-aae77247',
                                                                            'migrated-d7ff1c5b',
                                                                            'migrated-50fc56a7',
                                                                            '49c831f6',
                                                                            'neutral-contract'],
                                                                 'in': ['first-pack', 'v2', 'neutral'],
                                                                 'value': {'deny': ['vinc.delete']}}],
                                               'disallowed_tools': [{'absent': True,
                                                                     'builds': ['0fb7efb1',
                                                                                '736edc05',
                                                                                'aae77247',
                                                                                'd7ff1c5b',
                                                                                '50fc56a7',
                                                                                'migrated-0fb7efb1',
                                                                                'migrated-736edc05',
                                                                                'migrated-aae77247',
                                                                                'migrated-d7ff1c5b',
                                                                                'migrated-50fc56a7',
                                                                                'neutral-contract'],
                                                                     'in': ['first-pack', 'neutral']},
                                                                    {'builds': ['49c831f6'],
                                                                     'in': ['v2'],
                                                                     'value': ['vinc_delete',
                                                                               'vinc_merge_nodes',
                                                                               'vinc_doc_delete']}],
                                               'gates': [{'builds': ['0fb7efb1',
                                                                     '736edc05',
                                                                     'aae77247',
                                                                     'd7ff1c5b'],
                                                          'in': ['first-pack'],
                                                          'value': []},
                                                         {'builds': ['50fc56a7',
                                                                     'migrated-0fb7efb1',
                                                                     'migrated-736edc05',
                                                                     'migrated-aae77247',
                                                                     'migrated-d7ff1c5b',
                                                                     'migrated-50fc56a7',
                                                                     '49c831f6',
                                                                     'neutral-contract'],
                                                          'in': ['first-pack', 'v2', 'neutral'],
                                                          'value': [{'check': {'type': 'person_only'},
                                                                     'id': 'person_only',
                                                                     'on_fail': 'interrupt'},
                                                                    {'check': {'type': 'side_effect_evidence'},
                                                                     'id': 'side_effect_evidence',
                                                                     'on_fail': 'block'},
                                                                    {'check': {'type': 'handoff_manifest'},
                                                                     'id': 'handoff_manifest',
                                                                     'on_fail': 'block'}]}],
                                               'mission': [{'builds': ['0fb7efb1',
                                                                       '736edc05',
                                                                       'aae77247',
                                                                       'd7ff1c5b',
                                                                       '50fc56a7',
                                                                       'migrated-0fb7efb1',
                                                                       'migrated-736edc05',
                                                                       'migrated-aae77247',
                                                                       'migrated-d7ff1c5b',
                                                                       'migrated-50fc56a7'],
                                                            'in': ['first-pack'],
                                                            'value': 'Take documents in: store the source '
                                                                     'with vinc_doc_put, preview extraction, '
                                                                     'link mentions, and propose one topic '
                                                                     'per document.'},
                                                           {'builds': ['49c831f6', 'neutral-contract'],
                                                            'in': ['v2', 'neutral'],
                                                            'value': 'Write the record region of a report '
                                                                     'into the graph so that it matches '
                                                                     'GRAPH.md and the procedure '
                                                                     'record-in-the-graph, then read it '
                                                                     'back.'}],
                                               'never': [{'builds': ['0fb7efb1',
                                                                     '736edc05',
                                                                     'aae77247',
                                                                     'd7ff1c5b',
                                                                     '50fc56a7',
                                                                     'migrated-0fb7efb1',
                                                                     'migrated-736edc05',
                                                                     'migrated-aae77247',
                                                                     'migrated-d7ff1c5b',
                                                                     'migrated-50fc56a7'],
                                                          'in': ['first-pack'],
                                                          'value': ['apply an extraction preview without a '
                                                                    "person's review",
                                                                    'invent a topic name inline: propose it '
                                                                    'and say why',
                                                                    "paste a document's text into a record"]},
                                                         {'builds': ['49c831f6', 'neutral-contract'],
                                                          'in': ['v2', 'neutral'],
                                                          'value': ['write a node, edge or document without '
                                                                    'a source',
                                                                    'write a Decision that no person made',
                                                                    'copy a node or document from another '
                                                                    'space',
                                                                    'call vinc_delete or vinc_merge_nodes']}],
                                               'never_checks': [{'absent': True,
                                                                 'builds': ['0fb7efb1',
                                                                            '736edc05',
                                                                            'aae77247',
                                                                            'd7ff1c5b'],
                                                                 'in': ['first-pack']},
                                                                {'builds': ['50fc56a7',
                                                                            'migrated-0fb7efb1',
                                                                            'migrated-736edc05',
                                                                            'migrated-aae77247',
                                                                            'migrated-d7ff1c5b',
                                                                            'migrated-50fc56a7'],
                                                                 'in': ['first-pack'],
                                                                 'value': []},
                                                                {'builds': ['49c831f6', 'neutral-contract'],
                                                                 'in': ['v2', 'neutral'],
                                                                 'value': [{'actions': ['graph_delete',
                                                                                        'graph_merge'],
                                                                            'type': 'forbidden_actions'}]}],
                                               'paths': [{'builds': ['0fb7efb1',
                                                                     '736edc05',
                                                                     'aae77247',
                                                                     'd7ff1c5b',
                                                                     '50fc56a7',
                                                                     'migrated-0fb7efb1',
                                                                     'migrated-736edc05',
                                                                     'migrated-aae77247',
                                                                     'migrated-d7ff1c5b',
                                                                     'migrated-50fc56a7',
                                                                     '49c831f6',
                                                                     'neutral-contract'],
                                                          'in': ['first-pack', 'v2', 'neutral'],
                                                          'value': []}],
                                               'person_only': [{'builds': ['0fb7efb1',
                                                                           '736edc05',
                                                                           'aae77247',
                                                                           'd7ff1c5b'],
                                                                'in': ['first-pack'],
                                                                'value': ['applying an extraction',
                                                                          'approving a new topic']},
                                                               {'builds': ['50fc56a7',
                                                                           'migrated-0fb7efb1',
                                                                           'migrated-736edc05',
                                                                           'migrated-aae77247',
                                                                           'migrated-d7ff1c5b',
                                                                           'migrated-50fc56a7'],
                                                                'in': ['first-pack'],
                                                                'value': [{'action': 'accept_concept',
                                                                           'reason': 'applying an '
                                                                                     'extraction'},
                                                                          {'action': 'ratification',
                                                                           'reason': 'approving a new '
                                                                                     'topic'}]},
                                                               {'builds': ['49c831f6', 'neutral-contract'],
                                                                'in': ['v2', 'neutral'],
                                                                'value': [{'action': 'ratification',
                                                                           'reason': 'approving a proposal, '
                                                                                     'a type or a topic'},
                                                                          {'action': 'deletion',
                                                                           'reason': 'deleting anything'}]}],
                                               'procedures': [{'absent': True,
                                                               'builds': ['0fb7efb1',
                                                                          '736edc05',
                                                                          'aae77247',
                                                                          'd7ff1c5b',
                                                                          '50fc56a7',
                                                                          'migrated-0fb7efb1',
                                                                          'migrated-736edc05',
                                                                          'migrated-aae77247',
                                                                          'migrated-d7ff1c5b',
                                                                          'migrated-50fc56a7'],
                                                               'in': ['first-pack']},
                                                              {'builds': ['49c831f6', 'neutral-contract'],
                                                               'in': ['v2', 'neutral'],
                                                               'value': ['concept:procedure-record-in-the-graph',
                                                                         'concept:procedure-keep-the-graph-honest',
                                                                         'concept:procedure-curate-documents']}],
                                               'reads': [{'builds': ['0fb7efb1',
                                                                     '736edc05',
                                                                     'aae77247',
                                                                     'd7ff1c5b',
                                                                     '50fc56a7',
                                                                     'migrated-0fb7efb1',
                                                                     'migrated-736edc05',
                                                                     'migrated-aae77247',
                                                                     'migrated-d7ff1c5b',
                                                                     'migrated-50fc56a7',
                                                                     '49c831f6',
                                                                     'neutral-contract'],
                                                          'in': ['first-pack', 'v2', 'neutral'],
                                                          'value': []}],
                                               'repos': [{'builds': ['0fb7efb1',
                                                                     '736edc05',
                                                                     'aae77247',
                                                                     'd7ff1c5b',
                                                                     '50fc56a7',
                                                                     'migrated-0fb7efb1',
                                                                     'migrated-736edc05',
                                                                     'migrated-aae77247',
                                                                     'migrated-d7ff1c5b',
                                                                     'migrated-50fc56a7',
                                                                     '49c831f6',
                                                                     'neutral-contract'],
                                                          'in': ['first-pack', 'v2', 'neutral'],
                                                          'value': []}],
                                               'rung': [{'builds': ['0fb7efb1',
                                                                    '736edc05',
                                                                    'aae77247',
                                                                    'd7ff1c5b',
                                                                    '50fc56a7',
                                                                    'migrated-0fb7efb1',
                                                                    'migrated-736edc05',
                                                                    'migrated-aae77247',
                                                                    'migrated-d7ff1c5b',
                                                                    'migrated-50fc56a7'],
                                                         'in': ['first-pack'],
                                                         'value': 'strong'},
                                                        {'builds': ['49c831f6', 'neutral-contract'],
                                                         'in': ['v2', 'neutral'],
                                                         'value': 'fast'}],
                                               'starter': [{'absent': True,
                                                            'builds': ['0fb7efb1',
                                                                       '736edc05',
                                                                       'aae77247',
                                                                       'd7ff1c5b',
                                                                       '50fc56a7'],
                                                            'in': ['first-pack']},
                                                           {'builds': ['migrated-0fb7efb1',
                                                                       'migrated-736edc05',
                                                                       'migrated-aae77247',
                                                                       'migrated-d7ff1c5b',
                                                                       'migrated-50fc56a7',
                                                                       '49c831f6',
                                                                       'neutral-contract'],
                                                            'in': ['first-pack', 'v2', 'neutral'],
                                                            'value': True}],
                                               'tier': [{'builds': ['0fb7efb1',
                                                                    '736edc05',
                                                                    'aae77247',
                                                                    'd7ff1c5b',
                                                                    '50fc56a7',
                                                                    'migrated-0fb7efb1',
                                                                    'migrated-736edc05',
                                                                    'migrated-aae77247',
                                                                    'migrated-d7ff1c5b',
                                                                    'migrated-50fc56a7'],
                                                         'in': ['first-pack'],
                                                         'value': 'execute'},
                                                        {'builds': ['49c831f6', 'neutral-contract'],
                                                         'in': ['v2', 'neutral'],
                                                         'value': 'knowledge'}],
                                               'tool_note': [{'builds': ['0fb7efb1',
                                                                         '736edc05',
                                                                         'aae77247',
                                                                         'd7ff1c5b',
                                                                         '50fc56a7',
                                                                         'migrated-0fb7efb1',
                                                                         'migrated-736edc05',
                                                                         'migrated-aae77247',
                                                                         'migrated-d7ff1c5b',
                                                                         'migrated-50fc56a7'],
                                                              'in': ['first-pack'],
                                                              'value': 'vinc_doc_extract previews candidates '
                                                                       "and applies nothing. Read GRAPH.md's "
                                                                       'Topics section before proposing a '
                                                                       'topic, and reuse a string from '
                                                                       'vinc_domains verbatim when one '
                                                                       'fits.'},
                                                             {'builds': ['49c831f6', 'neutral-contract'],
                                                              'in': ['v2', 'neutral'],
                                                              'value': 'Read your own node first, then '
                                                                       'concept:procedure-record-in-the-graph '
                                                                       'and the procedure named for the '
                                                                       "task. A procedure's never, "
                                                                       'person_only and gates apply together '
                                                                       'with yours. Take what you write from '
                                                                       'the record region of the report, '
                                                                       'never from memory; when the region '
                                                                       'leaves something out, ask its author '
                                                                       'before you fill it in.'}],
                                               'writes_graph': [{'builds': ['0fb7efb1',
                                                                            '736edc05',
                                                                            'aae77247',
                                                                            'd7ff1c5b',
                                                                            '50fc56a7',
                                                                            'migrated-0fb7efb1',
                                                                            'migrated-736edc05',
                                                                            'migrated-aae77247',
                                                                            'migrated-d7ff1c5b',
                                                                            'migrated-50fc56a7'],
                                                                 'in': ['first-pack'],
                                                                 'value': ['document', 'concept', 'record']},
                                                                {'builds': ['49c831f6', 'neutral-contract'],
                                                                 'in': ['v2', 'neutral'],
                                                                 'value': ['concept',
                                                                           'record',
                                                                           'decision',
                                                                           'episode',
                                                                           'document']}]},
                                     'tags': [{'builds': ['0fb7efb1',
                                                          '736edc05',
                                                          'aae77247',
                                                          'd7ff1c5b',
                                                          '50fc56a7',
                                                          'migrated-0fb7efb1',
                                                          'migrated-736edc05',
                                                          'migrated-aae77247',
                                                          'migrated-d7ff1c5b',
                                                          'migrated-50fc56a7'],
                                               'in': ['first-pack'],
                                               'value': ['agent', 'execute', 'role']},
                                              {'builds': ['49c831f6', 'neutral-contract'],
                                               'in': ['v2', 'neutral'],
                                               'value': ['agent', 'knowledge', 'role']}],
                                     'title': [{'builds': ['0fb7efb1'],
                                                'in': ['first-pack'],
                                                'value': 'Agent role: curator'},
                                               {'builds': ['736edc05',
                                                           'aae77247',
                                                           'd7ff1c5b',
                                                           '50fc56a7',
                                                           'migrated-0fb7efb1',
                                                           'migrated-736edc05',
                                                           'migrated-aae77247',
                                                           'migrated-d7ff1c5b',
                                                           'migrated-50fc56a7'],
                                                'in': ['first-pack'],
                                                'value': 'Document curator'},
                                               {'builds': ['49c831f6', 'neutral-contract'],
                                                'in': ['v2', 'neutral'],
                                                'value': 'Curator'}]},
           'concept:agent-maker': {'one_liner': [{'builds': ['2a6d82ec',
                                                             'fd210056',
                                                             '49c831f6',
                                                             'neutral-contract'],
                                                  'in': ['pack-2026-11-04', 'v2', 'neutral'],
                                                  'value': 'Do the work in one context: read the procedure '
                                                           'the task needs by address, work inside what that '
                                                           'procedure declares, and leave one result the '
                                                           'Checker can verify. One loop; add a second agent '
                                                           'only for an independent check.'}],
                                   'props': {'capabilities': [{'builds': ['2a6d82ec',
                                                                          'fd210056',
                                                                          '49c831f6',
                                                                          'neutral-contract'],
                                                               'in': ['pack-2026-11-04', 'v2', 'neutral'],
                                                               'value': {'deny': ['vinc.delete']}}],
                                             'disallowed_tools': [{'builds': ['2a6d82ec',
                                                                              'fd210056',
                                                                              '49c831f6'],
                                                                   'in': ['pack-2026-11-04', 'v2'],
                                                                   'value': ['vinc_delete',
                                                                             'vinc_merge_nodes',
                                                                             'vinc_doc_delete']},
                                                                  {'absent': True,
                                                                   'builds': ['neutral-contract'],
                                                                   'in': ['neutral']}],
                                             'gates': [{'builds': ['2a6d82ec',
                                                                   'fd210056',
                                                                   '49c831f6',
                                                                   'neutral-contract'],
                                                        'in': ['pack-2026-11-04', 'v2', 'neutral'],
                                                        'value': [{'check': {'type': 'person_only'},
                                                                   'id': 'person_only',
                                                                   'on_fail': 'interrupt'},
                                                                  {'check': {'type': 'side_effect_evidence'},
                                                                   'id': 'side_effect_evidence',
                                                                   'on_fail': 'block'},
                                                                  {'check': {'type': 'handoff_manifest'},
                                                                   'id': 'handoff_manifest',
                                                                   'on_fail': 'block'}]}],
                                             'mission': [{'builds': ['2a6d82ec',
                                                                     'fd210056',
                                                                     '49c831f6',
                                                                     'neutral-contract'],
                                                          'in': ['pack-2026-11-04', 'v2', 'neutral'],
                                                          'value': 'Do the work in one context: read the '
                                                                   'procedure the task needs by address, '
                                                                   'work inside what that procedure '
                                                                   'declares, and leave one result the '
                                                                   'Checker can verify. One loop; add a '
                                                                   'second agent only for an independent '
                                                                   'check.'}],
                                             'never': [{'builds': ['2a6d82ec', 'fd210056'],
                                                        'in': ['pack-2026-11-04'],
                                                        'value': ['merge, deploy, push a tag, publish or '
                                                                  'send anything outward without the '
                                                                  "person's approval for that action",
                                                                  "delete or overwrite the person's files, "
                                                                  'buy anything, or handle passwords or '
                                                                  'verification codes',
                                                                  "edit the Checker's verdict or the checks "
                                                                  'the Checker ran',
                                                                  'widen the task past the package or the '
                                                                  "active procedure's declared scope",
                                                                  'call vinc_delete or vinc_merge_nodes']},
                                                       {'builds': ['49c831f6', 'neutral-contract'],
                                                        'in': ['v2', 'neutral'],
                                                        'value': ['merge, deploy, push a tag, publish or '
                                                                  'send anything outward without the '
                                                                  "person's approval for that action",
                                                                  "delete or overwrite the person's files, "
                                                                  'buy anything, or handle passwords or '
                                                                  'verification codes',
                                                                  "edit the Checker's verdict or the checks "
                                                                  'the Checker ran',
                                                                  'widen the task past the package or the '
                                                                  "active procedure's declared scope",
                                                                  'call vinc_delete or vinc_merge_nodes',
                                                                  'write to the graph outside the procedure '
                                                                  'record-in-the-graph']}],
                                             'never_checks': [{'builds': ['2a6d82ec',
                                                                          'fd210056',
                                                                          '49c831f6',
                                                                          'neutral-contract'],
                                                               'in': ['pack-2026-11-04', 'v2', 'neutral'],
                                                               'value': [{'actions': ['merge',
                                                                                      'graph_delete',
                                                                                      'graph_merge'],
                                                                          'type': 'forbidden_actions'}]}],
                                             'paths': [{'builds': ['2a6d82ec',
                                                                   'fd210056',
                                                                   '49c831f6',
                                                                   'neutral-contract'],
                                                        'in': ['pack-2026-11-04', 'v2', 'neutral'],
                                                        'value': []}],
                                             'person_only': [{'builds': ['2a6d82ec',
                                                                         'fd210056',
                                                                         '49c831f6',
                                                                         'neutral-contract'],
                                                              'in': ['pack-2026-11-04', 'v2', 'neutral'],
                                                              'value': [{'action': 'merge',
                                                                         'reason': 'merging a change'},
                                                                        {'action': 'migration',
                                                                         'reason': 'a schema or data '
                                                                                   'migration against live '
                                                                                   'data'},
                                                                        {'action': 'push_tag',
                                                                         'reason': 'pushing a tag'},
                                                                        {'action': 'publish',
                                                                         'reason': 'publishing a release or '
                                                                                   'a package'},
                                                                        {'action': 'send',
                                                                         'reason': 'sending mail or '
                                                                                   'messages'}]}],
                                             'procedures': [{'builds': ['2a6d82ec', 'fd210056'],
                                                             'in': ['pack-2026-11-04'],
                                                             'value': ['concept:procedure-keep-the-graph-honest',
                                                                       'concept:procedure-research-from-measurement',
                                                                       'concept:procedure-curate-documents']},
                                                            {'builds': ['49c831f6', 'neutral-contract'],
                                                             'in': ['v2', 'neutral'],
                                                             'value': ['concept:procedure-research-from-measurement']}],
                                             'reads': [{'builds': ['2a6d82ec',
                                                                   'fd210056',
                                                                   '49c831f6',
                                                                   'neutral-contract'],
                                                        'in': ['pack-2026-11-04', 'v2', 'neutral'],
                                                        'value': []}],
                                             'repos': [{'builds': ['2a6d82ec',
                                                                   'fd210056',
                                                                   '49c831f6',
                                                                   'neutral-contract'],
                                                        'in': ['pack-2026-11-04', 'v2', 'neutral'],
                                                        'value': []}],
                                             'rung': [{'builds': ['2a6d82ec',
                                                                  'fd210056',
                                                                  '49c831f6',
                                                                  'neutral-contract'],
                                                       'in': ['pack-2026-11-04', 'v2', 'neutral'],
                                                       'value': 'strong'}],
                                             'starter': [{'absent': True,
                                                          'builds': ['2a6d82ec'],
                                                          'in': ['pack-2026-11-04']},
                                                         {'builds': ['fd210056',
                                                                     '49c831f6',
                                                                     'neutral-contract'],
                                                          'in': ['pack-2026-11-04', 'v2', 'neutral'],
                                                          'value': True}],
                                             'tier': [{'builds': ['2a6d82ec',
                                                                  'fd210056',
                                                                  '49c831f6',
                                                                  'neutral-contract'],
                                                       'in': ['pack-2026-11-04', 'v2', 'neutral'],
                                                       'value': 'execute'}],
                                             'tool_note': [{'builds': ['2a6d82ec', 'fd210056'],
                                                            'in': ['pack-2026-11-04'],
                                                            'value': 'Read your own node first, then the '
                                                                     'procedure named for the task (its id '
                                                                     'starts with concept:procedure-). A '
                                                                     "procedure's never, person_only and "
                                                                     'gates apply together with yours. Call '
                                                                     'vinc_conventions before the first '
                                                                     'write. When the task needs know-how '
                                                                     'this space does not hold, add a '
                                                                     'procedure node, not another agent.'},
                                                           {'builds': ['49c831f6', 'neutral-contract'],
                                                            'in': ['v2', 'neutral'],
                                                            'value': 'Read your own node first, then the '
                                                                     'procedure named for the task (its id '
                                                                     'starts with concept:procedure-). A '
                                                                     "procedure's never, person_only and "
                                                                     'gates apply together with yours. What '
                                                                     'belongs in the graph goes into the '
                                                                     'record region of your result; whoever '
                                                                     'writes it, you or another role, '
                                                                     'follows '
                                                                     'concept:procedure-record-in-the-graph. '
                                                                     'When the task needs know-how this '
                                                                     'space does not hold, add a procedure '
                                                                     'node, not another agent.'}],
                                             'writes_graph': [{'builds': ['2a6d82ec', 'fd210056'],
                                                               'in': ['pack-2026-11-04'],
                                                               'value': ['episode', 'record']},
                                                              {'builds': ['49c831f6', 'neutral-contract'],
                                                               'in': ['v2', 'neutral'],
                                                               'value': []}]},
                                   'tags': [{'builds': ['2a6d82ec',
                                                        'fd210056',
                                                        '49c831f6',
                                                        'neutral-contract'],
                                             'in': ['pack-2026-11-04', 'v2', 'neutral'],
                                             'value': ['agent', 'execute', 'role']}],
                                   'title': [{'builds': ['2a6d82ec',
                                                         'fd210056',
                                                         '49c831f6',
                                                         'neutral-contract'],
                                              'in': ['pack-2026-11-04', 'v2', 'neutral'],
                                              'value': 'Maker'}]},
           'concept:procedure-curate-documents': {'one_liner': [{'builds': ['2a6d82ec',
                                                                            'fd210056',
                                                                            '49c831f6',
                                                                            'neutral-contract'],
                                                                 'in': ['pack-2026-11-04', 'v2', 'neutral'],
                                                                 'value': 'Take documents in and propose one '
                                                                          'topic for each with evidence. Use '
                                                                          'when new material arrives.'}],
                                                  'props': {'agent': [{'builds': ['2a6d82ec', 'fd210056'],
                                                                       'in': ['pack-2026-11-04'],
                                                                       'value': 'concept:agent-maker'},
                                                                      {'builds': ['49c831f6',
                                                                                  'neutral-contract'],
                                                                       'in': ['v2', 'neutral'],
                                                                       'value': 'concept:agent-curator'}],
                                                            'description': [{'builds': ['2a6d82ec',
                                                                                        'fd210056',
                                                                                        '49c831f6',
                                                                                        'neutral-contract'],
                                                                             'in': ['pack-2026-11-04',
                                                                                    'v2',
                                                                                    'neutral'],
                                                                             'value': 'Take documents in and '
                                                                                      'propose one topic for '
                                                                                      'each with evidence. '
                                                                                      'Use when new material '
                                                                                      'arrives.'}],
                                                            'from_role': [{'builds': ['2a6d82ec'],
                                                                           'in': ['pack-2026-11-04'],
                                                                           'value': 'concept:agent-curator'},
                                                                          {'absent': True,
                                                                           'builds': ['fd210056',
                                                                                      '49c831f6',
                                                                                      'neutral-contract'],
                                                                           'in': ['pack-2026-11-04',
                                                                                  'v2',
                                                                                  'neutral']}],
                                                            'gates': [{'builds': ['2a6d82ec',
                                                                                  'fd210056',
                                                                                  '49c831f6',
                                                                                  'neutral-contract'],
                                                                       'in': ['pack-2026-11-04',
                                                                              'v2',
                                                                              'neutral'],
                                                                       'value': []}],
                                                            'kind': [{'builds': ['2a6d82ec',
                                                                                 'fd210056',
                                                                                 '49c831f6',
                                                                                 'neutral-contract'],
                                                                      'in': ['pack-2026-11-04',
                                                                             'v2',
                                                                             'neutral'],
                                                                      'value': 'procedure'}],
                                                            'mission': [{'builds': ['2a6d82ec'],
                                                                         'in': ['pack-2026-11-04'],
                                                                         'value': 'Take documents in: store '
                                                                                  'the source with '
                                                                                  'vinc_doc_put, preview '
                                                                                  'extraction, link '
                                                                                  'mentions, and propose one '
                                                                                  'topic per document.'},
                                                                        {'absent': True,
                                                                         'builds': ['fd210056',
                                                                                    '49c831f6',
                                                                                    'neutral-contract'],
                                                                         'in': ['pack-2026-11-04',
                                                                                'v2',
                                                                                'neutral']}],
                                                            'never': [{'builds': ['2a6d82ec',
                                                                                  'fd210056',
                                                                                  '49c831f6',
                                                                                  'neutral-contract'],
                                                                       'in': ['pack-2026-11-04',
                                                                              'v2',
                                                                              'neutral'],
                                                                       'value': ['apply an extraction '
                                                                                 "preview without a person's "
                                                                                 'review',
                                                                                 'invent a topic name '
                                                                                 'inline: propose it and say '
                                                                                 'why',
                                                                                 "paste a document's text "
                                                                                 'into a record']}],
                                                            'never_checks': [{'builds': ['2a6d82ec',
                                                                                         'fd210056',
                                                                                         '49c831f6',
                                                                                         'neutral-contract'],
                                                                              'in': ['pack-2026-11-04',
                                                                                     'v2',
                                                                                     'neutral'],
                                                                              'value': []}],
                                                            'paths': [{'builds': ['2a6d82ec',
                                                                                  'fd210056',
                                                                                  '49c831f6',
                                                                                  'neutral-contract'],
                                                                       'in': ['pack-2026-11-04',
                                                                              'v2',
                                                                              'neutral'],
                                                                       'value': []}],
                                                            'person_only': [{'builds': ['2a6d82ec',
                                                                                        'fd210056'],
                                                                             'in': ['pack-2026-11-04'],
                                                                             'value': [{'action': 'accept_concept',
                                                                                        'reason': 'applying '
                                                                                                  'an '
                                                                                                  'extraction'},
                                                                                       {'action': 'ratification',
                                                                                        'reason': 'approving '
                                                                                                  'a new '
                                                                                                  'topic'}]},
                                                                            {'builds': ['49c831f6',
                                                                                        'neutral-contract'],
                                                                             'in': ['v2', 'neutral'],
                                                                             'value': [{'action': 'accept_concept',
                                                                                        'reason': 'applying '
                                                                                                  'an '
                                                                                                  'extraction'}]}],
                                                            'reads': [{'builds': ['2a6d82ec',
                                                                                  'fd210056',
                                                                                  '49c831f6',
                                                                                  'neutral-contract'],
                                                                       'in': ['pack-2026-11-04',
                                                                              'v2',
                                                                              'neutral'],
                                                                       'value': []}],
                                                            'repos': [{'builds': ['2a6d82ec',
                                                                                  'fd210056',
                                                                                  '49c831f6',
                                                                                  'neutral-contract'],
                                                                       'in': ['pack-2026-11-04',
                                                                              'v2',
                                                                              'neutral'],
                                                                       'value': []}],
                                                            'rung': [{'builds': ['2a6d82ec'],
                                                                      'in': ['pack-2026-11-04'],
                                                                      'value': 'strong'},
                                                                     {'absent': True,
                                                                      'builds': ['fd210056',
                                                                                 '49c831f6',
                                                                                 'neutral-contract'],
                                                                      'in': ['pack-2026-11-04',
                                                                             'v2',
                                                                             'neutral']}],
                                                            'starter': [{'absent': True,
                                                                         'builds': ['2a6d82ec'],
                                                                         'in': ['pack-2026-11-04']},
                                                                        {'builds': ['fd210056',
                                                                                    '49c831f6',
                                                                                    'neutral-contract'],
                                                                         'in': ['pack-2026-11-04',
                                                                                'v2',
                                                                                'neutral'],
                                                                         'value': True}],
                                                            'steps': [{'absent': True,
                                                                       'builds': ['2a6d82ec'],
                                                                       'in': ['pack-2026-11-04']},
                                                                      {'builds': ['fd210056', '49c831f6'],
                                                                       'in': ['pack-2026-11-04', 'v2'],
                                                                       'value': ['Store the source with '
                                                                                 'vinc_doc_put.',
                                                                                 'Preview the extraction '
                                                                                 'with vinc_doc_extract; it '
                                                                                 'applies nothing.',
                                                                                 'Link the mentions the '
                                                                                 'preview finds to nodes '
                                                                                 'that already exist.',
                                                                                 "Read GRAPH.md's Topics "
                                                                                 'section and vinc_domains, '
                                                                                 'then propose one topic per '
                                                                                 'document and say why.',
                                                                                 'Reuse a topic string from '
                                                                                 'vinc_domains verbatim when '
                                                                                 'one fits.',
                                                                                 'Leave applying the '
                                                                                 'extraction and approving a '
                                                                                 'new topic to the person.']},
                                                                      {'builds': ['neutral-contract'],
                                                                       'in': ['neutral'],
                                                                       'value': ['Store the source with '
                                                                                 'vinc_doc_put.',
                                                                                 'Preview the extraction '
                                                                                 'with '
                                                                                 'vinc_doc_extract_preview; '
                                                                                 'it applies nothing.',
                                                                                 'Link the mentions the '
                                                                                 'preview finds to nodes '
                                                                                 'that already exist.',
                                                                                 "Read GRAPH.md's Topics "
                                                                                 'section and vinc_domains, '
                                                                                 'then propose one topic per '
                                                                                 'document and say why.',
                                                                                 'Reuse a topic string from '
                                                                                 'vinc_domains verbatim when '
                                                                                 'one fits.',
                                                                                 'Leave applying the '
                                                                                 'extraction and approving a '
                                                                                 'new topic to the '
                                                                                 'person.']}],
                                                            'tier': [{'builds': ['2a6d82ec'],
                                                                      'in': ['pack-2026-11-04'],
                                                                      'value': 'execute'},
                                                                     {'absent': True,
                                                                      'builds': ['fd210056',
                                                                                 '49c831f6',
                                                                                 'neutral-contract'],
                                                                      'in': ['pack-2026-11-04',
                                                                             'v2',
                                                                             'neutral']}],
                                                            'tool_note': [{'builds': ['2a6d82ec'],
                                                                           'in': ['pack-2026-11-04'],
                                                                           'value': 'vinc_doc_extract '
                                                                                    'previews candidates and '
                                                                                    'applies nothing. Read '
                                                                                    "GRAPH.md's Topics "
                                                                                    'section before '
                                                                                    'proposing a topic, and '
                                                                                    'reuse a string from '
                                                                                    'vinc_domains verbatim '
                                                                                    'when one fits.'},
                                                                          {'absent': True,
                                                                           'builds': ['fd210056',
                                                                                      '49c831f6',
                                                                                      'neutral-contract'],
                                                                           'in': ['pack-2026-11-04',
                                                                                  'v2',
                                                                                  'neutral']}],
                                                            'writes_graph': [{'builds': ['2a6d82ec',
                                                                                         'fd210056',
                                                                                         '49c831f6',
                                                                                         'neutral-contract'],
                                                                              'in': ['pack-2026-11-04',
                                                                                     'v2',
                                                                                     'neutral'],
                                                                              'value': ['document',
                                                                                        'concept',
                                                                                        'record']}]},
                                                  'tags': [{'builds': ['2a6d82ec', 'fd210056'],
                                                            'in': ['pack-2026-11-04'],
                                                            'value': ['procedure', 'maker']},
                                                           {'builds': ['49c831f6', 'neutral-contract'],
                                                            'in': ['v2', 'neutral'],
                                                            'value': ['procedure', 'curator']}],
                                                  'title': [{'builds': ['2a6d82ec', 'fd210056'],
                                                             'in': ['pack-2026-11-04'],
                                                             'value': 'Curate documents (Maker procedure)'},
                                                            {'builds': ['49c831f6', 'neutral-contract'],
                                                             'in': ['v2', 'neutral'],
                                                             'value': 'Curate documents (Curator '
                                                                      'procedure)'}]},
           'concept:procedure-keep-the-graph-honest': {'one_liner': [{'builds': ['2a6d82ec',
                                                                                 'fd210056',
                                                                                 '49c831f6',
                                                                                 'neutral-contract'],
                                                                      'in': ['pack-2026-11-04',
                                                                             'v2',
                                                                             'neutral'],
                                                                      'value': 'Keep the graph honest: '
                                                                               'conventions, duplicates and '
                                                                               'topics. Propose merges and '
                                                                               'retopics with evidence, '
                                                                               'never apply them. Use when '
                                                                               'the graph needs tidying.'}],
                                                       'props': {'agent': [{'builds': ['2a6d82ec',
                                                                                       'fd210056'],
                                                                            'in': ['pack-2026-11-04'],
                                                                            'value': 'concept:agent-maker'},
                                                                           {'builds': ['49c831f6',
                                                                                       'neutral-contract'],
                                                                            'in': ['v2', 'neutral'],
                                                                            'value': 'concept:agent-curator'}],
                                                                 'capabilities': [{'builds': ['2a6d82ec',
                                                                                              'fd210056',
                                                                                              '49c831f6',
                                                                                              'neutral-contract'],
                                                                                   'in': ['pack-2026-11-04',
                                                                                          'v2',
                                                                                          'neutral'],
                                                                                   'value': {'deny': []}}],
                                                                 'description': [{'builds': ['2a6d82ec',
                                                                                             'fd210056',
                                                                                             '49c831f6',
                                                                                             'neutral-contract'],
                                                                                  'in': ['pack-2026-11-04',
                                                                                         'v2',
                                                                                         'neutral'],
                                                                                  'value': 'Keep the graph '
                                                                                           'honest: '
                                                                                           'conventions, '
                                                                                           'duplicates and '
                                                                                           'topics. Propose '
                                                                                           'merges and '
                                                                                           'retopics with '
                                                                                           'evidence, never '
                                                                                           'apply them. Use '
                                                                                           'when the graph '
                                                                                           'needs tidying.'}],
                                                                 'from_role': [{'builds': ['2a6d82ec'],
                                                                                'in': ['pack-2026-11-04'],
                                                                                'value': 'concept:agent-steward'},
                                                                               {'absent': True,
                                                                                'builds': ['fd210056',
                                                                                           '49c831f6',
                                                                                           'neutral-contract'],
                                                                                'in': ['pack-2026-11-04',
                                                                                       'v2',
                                                                                       'neutral']}],
                                                                 'gates': [{'builds': ['2a6d82ec',
                                                                                       'fd210056',
                                                                                       '49c831f6',
                                                                                       'neutral-contract'],
                                                                            'in': ['pack-2026-11-04',
                                                                                   'v2',
                                                                                   'neutral'],
                                                                            'value': []}],
                                                                 'kind': [{'builds': ['2a6d82ec',
                                                                                      'fd210056',
                                                                                      '49c831f6',
                                                                                      'neutral-contract'],
                                                                           'in': ['pack-2026-11-04',
                                                                                  'v2',
                                                                                  'neutral'],
                                                                           'value': 'procedure'}],
                                                                 'mission': [{'builds': ['2a6d82ec'],
                                                                              'in': ['pack-2026-11-04'],
                                                                              'value': 'Keep the graph '
                                                                                       'honest: conventions, '
                                                                                       'duplicates and '
                                                                                       'topics. Propose '
                                                                                       'merges and retopics '
                                                                                       'with evidence, and '
                                                                                       'never apply them.'},
                                                                             {'absent': True,
                                                                              'builds': ['fd210056',
                                                                                         '49c831f6',
                                                                                         'neutral-contract'],
                                                                              'in': ['pack-2026-11-04',
                                                                                     'v2',
                                                                                     'neutral']}],
                                                                 'never': [{'builds': ['2a6d82ec',
                                                                                       'fd210056',
                                                                                       '49c831f6',
                                                                                       'neutral-contract'],
                                                                            'in': ['pack-2026-11-04',
                                                                                   'v2',
                                                                                   'neutral'],
                                                                            'value': ['call vinc_delete, '
                                                                                      'vinc_merge_nodes or '
                                                                                      'vinc_doc_delete',
                                                                                      'ratify a proposed '
                                                                                      'type or a topic name',
                                                                                      'retopic a node '
                                                                                      'without reading its '
                                                                                      'stored props first: '
                                                                                      'props replace whole '
                                                                                      'on every write']}],
                                                                 'never_checks': [{'builds': ['2a6d82ec',
                                                                                              'fd210056',
                                                                                              '49c831f6',
                                                                                              'neutral-contract'],
                                                                                   'in': ['pack-2026-11-04',
                                                                                          'v2',
                                                                                          'neutral'],
                                                                                   'value': [{'actions': ['graph_delete',
                                                                                                          'graph_merge'],
                                                                                              'type': 'forbidden_actions'}]}],
                                                                 'paths': [{'builds': ['2a6d82ec',
                                                                                       'fd210056',
                                                                                       '49c831f6',
                                                                                       'neutral-contract'],
                                                                            'in': ['pack-2026-11-04',
                                                                                   'v2',
                                                                                   'neutral'],
                                                                            'value': []}],
                                                                 'person_only': [{'builds': ['2a6d82ec',
                                                                                             'fd210056'],
                                                                                  'in': ['pack-2026-11-04'],
                                                                                  'value': [{'action': 'ratification',
                                                                                             'reason': 'ratifying '
                                                                                                       'a '
                                                                                                       'proposal'},
                                                                                            {'action': 'deletion',
                                                                                             'reason': 'deleting '
                                                                                                       'anything'}]},
                                                                                 {'builds': ['49c831f6',
                                                                                             'neutral-contract'],
                                                                                  'in': ['v2', 'neutral'],
                                                                                  'value': []}],
                                                                 'reads': [{'builds': ['2a6d82ec',
                                                                                       'fd210056',
                                                                                       '49c831f6',
                                                                                       'neutral-contract'],
                                                                            'in': ['pack-2026-11-04',
                                                                                   'v2',
                                                                                   'neutral'],
                                                                            'value': []}],
                                                                 'repos': [{'builds': ['2a6d82ec',
                                                                                       'fd210056',
                                                                                       '49c831f6',
                                                                                       'neutral-contract'],
                                                                            'in': ['pack-2026-11-04',
                                                                                   'v2',
                                                                                   'neutral'],
                                                                            'value': []}],
                                                                 'rung': [{'builds': ['2a6d82ec'],
                                                                           'in': ['pack-2026-11-04'],
                                                                           'value': 'strong'},
                                                                          {'absent': True,
                                                                           'builds': ['fd210056',
                                                                                      '49c831f6',
                                                                                      'neutral-contract'],
                                                                           'in': ['pack-2026-11-04',
                                                                                  'v2',
                                                                                  'neutral']}],
                                                                 'session_close': [{'builds': ['2a6d82ec'],
                                                                                    'in': ['pack-2026-11-04'],
                                                                                    'value': 'Before the '
                                                                                             'session ends, '
                                                                                             'sort every '
                                                                                             'assertion you '
                                                                                             'made into '
                                                                                             'cited, assumed '
                                                                                             'or unmarked, '
                                                                                             'and write one '
                                                                                             'episode in the '
                                                                                             'domain the '
                                                                                             'work was '
                                                                                             'about, with an '
                                                                                             'about edge to '
                                                                                             'this role.'},
                                                                                   {'absent': True,
                                                                                    'builds': ['fd210056',
                                                                                               '49c831f6',
                                                                                               'neutral-contract'],
                                                                                    'in': ['pack-2026-11-04',
                                                                                           'v2',
                                                                                           'neutral']}],
                                                                 'starter': [{'absent': True,
                                                                              'builds': ['2a6d82ec'],
                                                                              'in': ['pack-2026-11-04']},
                                                                             {'builds': ['fd210056',
                                                                                         '49c831f6',
                                                                                         'neutral-contract'],
                                                                              'in': ['pack-2026-11-04',
                                                                                     'v2',
                                                                                     'neutral'],
                                                                              'value': True}],
                                                                 'steps': [{'absent': True,
                                                                            'builds': ['2a6d82ec'],
                                                                            'in': ['pack-2026-11-04']},
                                                                           {'builds': ['fd210056',
                                                                                       '49c831f6',
                                                                                       'neutral-contract'],
                                                                            'in': ['pack-2026-11-04',
                                                                                   'v2',
                                                                                   'neutral'],
                                                                            'value': ['Call vinc_conventions '
                                                                                      'before the first '
                                                                                      'write and read its '
                                                                                      'Roles and Topics '
                                                                                      'sections.',
                                                                                      'Find the work with '
                                                                                      'vinc_merge_candidates '
                                                                                      'and vinc_diagnose.',
                                                                                      "Read a node's stored "
                                                                                      'props before you '
                                                                                      'propose a retopic: '
                                                                                      'props replace whole '
                                                                                      'on every write.',
                                                                                      'Report each proposed '
                                                                                      'merge or retopic as a '
                                                                                      'record with its '
                                                                                      'evidence; do not '
                                                                                      'apply it.',
                                                                                      'Leave ratifying a '
                                                                                      'proposal and deleting '
                                                                                      'anything to the '
                                                                                      'person.']}],
                                                                 'tier': [{'builds': ['2a6d82ec'],
                                                                           'in': ['pack-2026-11-04'],
                                                                           'value': 'knowledge'},
                                                                          {'absent': True,
                                                                           'builds': ['fd210056',
                                                                                      '49c831f6',
                                                                                      'neutral-contract'],
                                                                           'in': ['pack-2026-11-04',
                                                                                  'v2',
                                                                                  'neutral']}],
                                                                 'tool_note': [{'builds': ['2a6d82ec'],
                                                                                'in': ['pack-2026-11-04'],
                                                                                'value': 'Call '
                                                                                         'vinc_conventions '
                                                                                         'before the first '
                                                                                         'write and read its '
                                                                                         'Roles and Topics '
                                                                                         'sections. '
                                                                                         'vinc_merge_candidates '
                                                                                         'and vinc_diagnose '
                                                                                         'find the work; '
                                                                                         'report it as '
                                                                                         'records, do not '
                                                                                         'fix it.'},
                                                                               {'absent': True,
                                                                                'builds': ['fd210056',
                                                                                           '49c831f6',
                                                                                           'neutral-contract'],
                                                                                'in': ['pack-2026-11-04',
                                                                                       'v2',
                                                                                       'neutral']}],
                                                                 'writes_graph': [{'builds': ['2a6d82ec',
                                                                                              'fd210056',
                                                                                              '49c831f6',
                                                                                              'neutral-contract'],
                                                                                   'in': ['pack-2026-11-04',
                                                                                          'v2',
                                                                                          'neutral'],
                                                                                   'value': ['record',
                                                                                             'episode']}]},
                                                       'tags': [{'builds': ['2a6d82ec', 'fd210056'],
                                                                 'in': ['pack-2026-11-04'],
                                                                 'value': ['procedure', 'maker']},
                                                                {'builds': ['49c831f6', 'neutral-contract'],
                                                                 'in': ['v2', 'neutral'],
                                                                 'value': ['procedure', 'curator']}],
                                                       'title': [{'builds': ['2a6d82ec', 'fd210056'],
                                                                  'in': ['pack-2026-11-04'],
                                                                  'value': 'Keep the graph honest (Maker '
                                                                           'procedure)'},
                                                                 {'builds': ['49c831f6', 'neutral-contract'],
                                                                  'in': ['v2', 'neutral'],
                                                                  'value': 'Keep the graph honest (Curator '
                                                                           'procedure)'}]},
           'concept:procedure-record-in-the-graph': {'one_liner': [{'builds': ['49c831f6',
                                                                               'neutral-contract'],
                                                                    'in': ['v2', 'neutral'],
                                                                    'value': 'Turn the record region of a '
                                                                             'report into nodes and edges '
                                                                             'that follow GRAPH.md, whoever '
                                                                             'writes them: search first, '
                                                                             'give every write a source, '
                                                                             'read back what was stored. Use '
                                                                             'whenever the graph is '
                                                                             'written.'}],
                                                     'props': {'agent': [{'builds': ['49c831f6',
                                                                                     'neutral-contract'],
                                                                          'in': ['v2', 'neutral'],
                                                                          'value': 'concept:agent-curator'}],
                                                               'description': [{'builds': ['49c831f6',
                                                                                           'neutral-contract'],
                                                                                'in': ['v2', 'neutral'],
                                                                                'value': 'Turn the record '
                                                                                         'region of a report '
                                                                                         'into nodes and '
                                                                                         'edges that follow '
                                                                                         'GRAPH.md, whoever '
                                                                                         'writes them: '
                                                                                         'search first, give '
                                                                                         'every write a '
                                                                                         'source, read back '
                                                                                         'what was stored. '
                                                                                         'Use whenever the '
                                                                                         'graph is '
                                                                                         'written.'}],
                                                               'gates': [{'builds': ['49c831f6',
                                                                                     'neutral-contract'],
                                                                          'in': ['v2', 'neutral'],
                                                                          'value': []}],
                                                               'kind': [{'builds': ['49c831f6',
                                                                                    'neutral-contract'],
                                                                         'in': ['v2', 'neutral'],
                                                                         'value': 'procedure'}],
                                                               'never': [{'builds': ['49c831f6',
                                                                                     'neutral-contract'],
                                                                          'in': ['v2', 'neutral'],
                                                                          'value': ['create a node or '
                                                                                    'document you did not '
                                                                                    'search for first',
                                                                                    'paste a conversation, a '
                                                                                    "log or a document's "
                                                                                    'text into a node']}],
                                                               'never_checks': [{'builds': ['49c831f6',
                                                                                            'neutral-contract'],
                                                                                 'in': ['v2', 'neutral'],
                                                                                 'value': []}],
                                                               'paths': [{'builds': ['49c831f6',
                                                                                     'neutral-contract'],
                                                                          'in': ['v2', 'neutral'],
                                                                          'value': []}],
                                                               'person_only': [{'builds': ['49c831f6',
                                                                                           'neutral-contract'],
                                                                                'in': ['v2', 'neutral'],
                                                                                'value': []}],
                                                               'reads': [{'builds': ['49c831f6',
                                                                                     'neutral-contract'],
                                                                          'in': ['v2', 'neutral'],
                                                                          'value': []}],
                                                               'repos': [{'builds': ['49c831f6',
                                                                                     'neutral-contract'],
                                                                          'in': ['v2', 'neutral'],
                                                                          'value': []}],
                                                               'starter': [{'builds': ['49c831f6',
                                                                                       'neutral-contract'],
                                                                            'in': ['v2', 'neutral'],
                                                                            'value': True}],
                                                               'steps': [{'builds': ['49c831f6',
                                                                                     'neutral-contract'],
                                                                          'in': ['v2', 'neutral'],
                                                                          'value': ['Read vinc_conventions: '
                                                                                    'it is the format of '
                                                                                    'this graph, and what it '
                                                                                    'says about ids, topics, '
                                                                                    'decisions and validity '
                                                                                    'applies to every write.',
                                                                                    'Search with vinc_search '
                                                                                    'before every new id, '
                                                                                    'and reuse what exists.',
                                                                                    'Before you reuse or tie '
                                                                                    'to a node, compare its '
                                                                                    'one_liner, domain and '
                                                                                    'source with the '
                                                                                    'subject; if they may '
                                                                                    'differ, create a '
                                                                                    'distinct node and name '
                                                                                    'the pair.',
                                                                                    'Put props.source on '
                                                                                    'every node: who decided '
                                                                                    'or what was read, and '
                                                                                    'when. A Decision is '
                                                                                    'written only when a '
                                                                                    'person made it; what an '
                                                                                    'agent chose is a '
                                                                                    'Record.',
                                                                                    'Write the nodes and '
                                                                                    'edges of the region in '
                                                                                    'one call. Tie each new '
                                                                                    'concept to one that '
                                                                                    'exists with an allowed '
                                                                                    'edge and evidence from '
                                                                                    "the nodes' own text.",
                                                                                    'Pass a topic to every '
                                                                                    'vinc_doc_put, and reuse '
                                                                                    'a topic string from '
                                                                                    'vinc_domains verbatim '
                                                                                    'when one fits.',
                                                                                    'After writing, run '
                                                                                    'vinc_diagnose: a new '
                                                                                    'component or orphan is '
                                                                                    'a failure to fix, or to '
                                                                                    'explain in the report '
                                                                                    'with the reason it '
                                                                                    'stays.',
                                                                                    'Read back each id you '
                                                                                    'wrote with vinc_node '
                                                                                    'and list the ids in the '
                                                                                    'report; a reply with '
                                                                                    'warnings or partial is '
                                                                                    'not done.']}],
                                                               'writes_graph': [{'builds': ['49c831f6',
                                                                                            'neutral-contract'],
                                                                                 'in': ['v2', 'neutral'],
                                                                                 'value': ['concept',
                                                                                           'record',
                                                                                           'decision',
                                                                                           'episode',
                                                                                           'document']}]},
                                                     'tags': [{'builds': ['49c831f6', 'neutral-contract'],
                                                               'in': ['v2', 'neutral'],
                                                               'value': ['procedure', 'curator']}],
                                                     'title': [{'builds': ['49c831f6', 'neutral-contract'],
                                                                'in': ['v2', 'neutral'],
                                                                'value': 'Record in the graph (Curator '
                                                                         'procedure)'}]},
           'concept:procedure-research-from-measurement': {'one_liner': [{'builds': ['2a6d82ec',
                                                                                     'fd210056',
                                                                                     '49c831f6',
                                                                                     'neutral-contract'],
                                                                          'in': ['pack-2026-11-04',
                                                                                 'v2',
                                                                                 'neutral'],
                                                                          'value': 'Research a question and '
                                                                                   'end in a document, its '
                                                                                   'concepts and an episode. '
                                                                                   'Never take the decision. '
                                                                                   'Use when a question '
                                                                                   'needs sources read and '
                                                                                   'compared.'}],
                                                           'props': {'agent': [{'builds': ['2a6d82ec',
                                                                                           'fd210056',
                                                                                           '49c831f6',
                                                                                           'neutral-contract'],
                                                                                'in': ['pack-2026-11-04',
                                                                                       'v2',
                                                                                       'neutral'],
                                                                                'value': 'concept:agent-maker'}],
                                                                     'description': [{'builds': ['2a6d82ec',
                                                                                                 'fd210056',
                                                                                                 '49c831f6',
                                                                                                 'neutral-contract'],
                                                                                      'in': ['pack-2026-11-04',
                                                                                             'v2',
                                                                                             'neutral'],
                                                                                      'value': 'Research a '
                                                                                               'question and '
                                                                                               'end in a '
                                                                                               'document, '
                                                                                               'its concepts '
                                                                                               'and an '
                                                                                               'episode. '
                                                                                               'Never take '
                                                                                               'the '
                                                                                               'decision. '
                                                                                               'Use when a '
                                                                                               'question '
                                                                                               'needs '
                                                                                               'sources read '
                                                                                               'and '
                                                                                               'compared.'}],
                                                                     'from_role': [{'builds': ['2a6d82ec'],
                                                                                    'in': ['pack-2026-11-04'],
                                                                                    'value': 'concept:agent-researcher'},
                                                                                   {'absent': True,
                                                                                    'builds': ['fd210056',
                                                                                               '49c831f6',
                                                                                               'neutral-contract'],
                                                                                    'in': ['pack-2026-11-04',
                                                                                           'v2',
                                                                                           'neutral']}],
                                                                     'gates': [{'builds': ['2a6d82ec',
                                                                                           'fd210056',
                                                                                           '49c831f6',
                                                                                           'neutral-contract'],
                                                                                'in': ['pack-2026-11-04',
                                                                                       'v2',
                                                                                       'neutral'],
                                                                                'value': []}],
                                                                     'kind': [{'builds': ['2a6d82ec',
                                                                                          'fd210056',
                                                                                          '49c831f6',
                                                                                          'neutral-contract'],
                                                                               'in': ['pack-2026-11-04',
                                                                                      'v2',
                                                                                      'neutral'],
                                                                               'value': 'procedure'}],
                                                                     'mission': [{'builds': ['2a6d82ec'],
                                                                                  'in': ['pack-2026-11-04'],
                                                                                  'value': 'Measured '
                                                                                           'research that '
                                                                                           'ends in a '
                                                                                           'document, its '
                                                                                           'concepts and an '
                                                                                           'episode. '
                                                                                           'Assemble the '
                                                                                           'material a '
                                                                                           'decision needs, '
                                                                                           'and never take '
                                                                                           'the decision.'},
                                                                                 {'absent': True,
                                                                                  'builds': ['fd210056',
                                                                                             '49c831f6',
                                                                                             'neutral-contract'],
                                                                                  'in': ['pack-2026-11-04',
                                                                                         'v2',
                                                                                         'neutral']}],
                                                                     'never': [{'builds': ['2a6d82ec',
                                                                                           'fd210056',
                                                                                           '49c831f6',
                                                                                           'neutral-contract'],
                                                                                'in': ['pack-2026-11-04',
                                                                                       'v2',
                                                                                       'neutral'],
                                                                                'value': ['write a decision '
                                                                                          'node in a '
                                                                                          "person's name",
                                                                                          'state a '
                                                                                          'measurement '
                                                                                          'without the call '
                                                                                          'or command that '
                                                                                          'produced it',
                                                                                          'create a concept '
                                                                                          'you did not '
                                                                                          'search for '
                                                                                          'first']}],
                                                                     'never_checks': [{'builds': ['2a6d82ec',
                                                                                                  'fd210056',
                                                                                                  '49c831f6',
                                                                                                  'neutral-contract'],
                                                                                       'in': ['pack-2026-11-04',
                                                                                              'v2',
                                                                                              'neutral'],
                                                                                       'value': []}],
                                                                     'paths': [{'builds': ['2a6d82ec',
                                                                                           'fd210056',
                                                                                           '49c831f6',
                                                                                           'neutral-contract'],
                                                                                'in': ['pack-2026-11-04',
                                                                                       'v2',
                                                                                       'neutral'],
                                                                                'value': []}],
                                                                     'person_only': [{'builds': ['2a6d82ec',
                                                                                                 'fd210056',
                                                                                                 '49c831f6',
                                                                                                 'neutral-contract'],
                                                                                      'in': ['pack-2026-11-04',
                                                                                             'v2',
                                                                                             'neutral'],
                                                                                      'value': [{'action': 'decision',
                                                                                                 'reason': 'the '
                                                                                                           'decision '
                                                                                                           'itself'}]}],
                                                                     'reads': [{'builds': ['2a6d82ec',
                                                                                           'fd210056',
                                                                                           '49c831f6',
                                                                                           'neutral-contract'],
                                                                                'in': ['pack-2026-11-04',
                                                                                       'v2',
                                                                                       'neutral'],
                                                                                'value': []}],
                                                                     'repos': [{'builds': ['2a6d82ec',
                                                                                           'fd210056',
                                                                                           '49c831f6',
                                                                                           'neutral-contract'],
                                                                                'in': ['pack-2026-11-04',
                                                                                       'v2',
                                                                                       'neutral'],
                                                                                'value': []}],
                                                                     'rung': [{'builds': ['2a6d82ec'],
                                                                               'in': ['pack-2026-11-04'],
                                                                               'value': 'strongest'},
                                                                              {'absent': True,
                                                                               'builds': ['fd210056',
                                                                                          '49c831f6',
                                                                                          'neutral-contract'],
                                                                               'in': ['pack-2026-11-04',
                                                                                      'v2',
                                                                                      'neutral']}],
                                                                     'starter': [{'absent': True,
                                                                                  'builds': ['2a6d82ec'],
                                                                                  'in': ['pack-2026-11-04']},
                                                                                 {'builds': ['fd210056',
                                                                                             '49c831f6',
                                                                                             'neutral-contract'],
                                                                                  'in': ['pack-2026-11-04',
                                                                                         'v2',
                                                                                         'neutral'],
                                                                                  'value': True}],
                                                                     'steps': [{'absent': True,
                                                                                'builds': ['2a6d82ec'],
                                                                                'in': ['pack-2026-11-04']},
                                                                               {'builds': ['fd210056'],
                                                                                'in': ['pack-2026-11-04'],
                                                                                'value': ['Search before '
                                                                                          'every new id.',
                                                                                          'Read and compare '
                                                                                          'the sources; '
                                                                                          'state each '
                                                                                          'measurement with '
                                                                                          'the call or '
                                                                                          'command that '
                                                                                          'produced it.',
                                                                                          'Store the '
                                                                                          'research document '
                                                                                          'with '
                                                                                          'vinc_doc_put.',
                                                                                          'Turn its reusable '
                                                                                          'ideas into '
                                                                                          'concepts linked '
                                                                                          'through the '
                                                                                          'document, never '
                                                                                          'pasted into a '
                                                                                          'record.',
                                                                                          'Hand over the '
                                                                                          'document and the '
                                                                                          'candidate '
                                                                                          "decision's "
                                                                                          'alternatives, '
                                                                                          'then stop: the '
                                                                                          'person decides.',
                                                                                          'Write one episode '
                                                                                          'that names what '
                                                                                          'was read and what '
                                                                                          'was found.']},
                                                                               {'builds': ['49c831f6',
                                                                                           'neutral-contract'],
                                                                                'in': ['v2', 'neutral'],
                                                                                'value': ['Search before '
                                                                                          'every new id.',
                                                                                          'Read and compare '
                                                                                          'the sources; '
                                                                                          'state each '
                                                                                          'measurement with '
                                                                                          'the call or '
                                                                                          'command that '
                                                                                          'produced it.',
                                                                                          'Draft the '
                                                                                          'research document '
                                                                                          'in your result, '
                                                                                          'with its sources.',
                                                                                          'Turn its reusable '
                                                                                          'ideas into '
                                                                                          'concepts to '
                                                                                          'record, linked '
                                                                                          'through the '
                                                                                          'document, never '
                                                                                          'pasted into a '
                                                                                          'record.',
                                                                                          'Hand over the '
                                                                                          'document and the '
                                                                                          'candidate '
                                                                                          "decision's "
                                                                                          'alternatives, '
                                                                                          'then stop: the '
                                                                                          'person decides.',
                                                                                          'Hand the record '
                                                                                          'region to whoever '
                                                                                          'writes: the '
                                                                                          'document, its '
                                                                                          'concepts and one '
                                                                                          'episode that '
                                                                                          'names what was '
                                                                                          'read and what was '
                                                                                          'found.']}],
                                                                     'tier': [{'builds': ['2a6d82ec'],
                                                                               'in': ['pack-2026-11-04'],
                                                                               'value': 'knowledge'},
                                                                              {'absent': True,
                                                                               'builds': ['fd210056',
                                                                                          '49c831f6',
                                                                                          'neutral-contract'],
                                                                               'in': ['pack-2026-11-04',
                                                                                      'v2',
                                                                                      'neutral']}],
                                                                     'tool_note': [{'builds': ['2a6d82ec'],
                                                                                    'in': ['pack-2026-11-04'],
                                                                                    'value': 'Search before '
                                                                                             'every new id. '
                                                                                             'A research '
                                                                                             'document goes '
                                                                                             'in through '
                                                                                             'vinc_doc_put; '
                                                                                             'its reusable '
                                                                                             'ideas become '
                                                                                             'concepts '
                                                                                             'linked through '
                                                                                             'the document, '
                                                                                             'never pasted '
                                                                                             'into a record. '
                                                                                             'Hand the '
                                                                                             'decision '
                                                                                             'material over '
                                                                                             'as a document '
                                                                                             'plus the '
                                                                                             'candidate '
                                                                                             "decision's "
                                                                                             'alternatives, '
                                                                                             'and stop.'},
                                                                                   {'absent': True,
                                                                                    'builds': ['fd210056',
                                                                                               '49c831f6',
                                                                                               'neutral-contract'],
                                                                                    'in': ['pack-2026-11-04',
                                                                                           'v2',
                                                                                           'neutral']}],
                                                                     'writes_graph': [{'builds': ['2a6d82ec',
                                                                                                  'fd210056'],
                                                                                       'in': ['pack-2026-11-04'],
                                                                                       'value': ['document',
                                                                                                 'concept',
                                                                                                 'episode']},
                                                                                      {'builds': ['49c831f6',
                                                                                                  'neutral-contract'],
                                                                                       'in': ['v2',
                                                                                              'neutral'],
                                                                                       'value': []}]},
                                                           'tags': [{'builds': ['2a6d82ec',
                                                                                'fd210056',
                                                                                '49c831f6',
                                                                                'neutral-contract'],
                                                                     'in': ['pack-2026-11-04',
                                                                            'v2',
                                                                            'neutral'],
                                                                     'value': ['procedure', 'maker']}],
                                                           'title': [{'builds': ['2a6d82ec',
                                                                                 'fd210056',
                                                                                 '49c831f6',
                                                                                 'neutral-contract'],
                                                                      'in': ['pack-2026-11-04',
                                                                             'v2',
                                                                             'neutral'],
                                                                      'value': 'Research from measurement '
                                                                               '(Maker procedure)'}]},
           'concept:procedure-review-claims': {'one_liner': [{'builds': ['2a6d82ec',
                                                                         'fd210056',
                                                                         '49c831f6',
                                                                         'neutral-contract'],
                                                              'in': ['pack-2026-11-04', 'v2', 'neutral'],
                                                              'value': 'Label every claim in a result as '
                                                                       'cited, assumed or unsourced and '
                                                                       'never edit. Use for every check the '
                                                                       'Checker runs.'}],
                                               'props': {'agent': [{'builds': ['2a6d82ec',
                                                                               'fd210056',
                                                                               '49c831f6',
                                                                               'neutral-contract'],
                                                                    'in': ['pack-2026-11-04',
                                                                           'v2',
                                                                           'neutral'],
                                                                    'value': 'concept:agent-checker'}],
                                                         'capabilities': [{'builds': ['2a6d82ec',
                                                                                      'fd210056',
                                                                                      '49c831f6',
                                                                                      'neutral-contract'],
                                                                           'in': ['pack-2026-11-04',
                                                                                  'v2',
                                                                                  'neutral'],
                                                                           'value': {'deny': ['vinc.write']}}],
                                                         'description': [{'builds': ['2a6d82ec',
                                                                                     'fd210056',
                                                                                     '49c831f6',
                                                                                     'neutral-contract'],
                                                                          'in': ['pack-2026-11-04',
                                                                                 'v2',
                                                                                 'neutral'],
                                                                          'value': 'Label every claim in a '
                                                                                   'result as cited, assumed '
                                                                                   'or unsourced and never '
                                                                                   'edit. Use for every '
                                                                                   'check the Checker '
                                                                                   'runs.'}],
                                                         'disallowed_tools': [{'builds': ['2a6d82ec',
                                                                                          'fd210056',
                                                                                          '49c831f6'],
                                                                               'in': ['pack-2026-11-04',
                                                                                      'v2'],
                                                                               'value': []},
                                                                              {'absent': True,
                                                                               'builds': ['neutral-contract'],
                                                                               'in': ['neutral']}],
                                                         'from_role': [{'builds': ['2a6d82ec'],
                                                                        'in': ['pack-2026-11-04'],
                                                                        'value': 'concept:agent-reviewer'},
                                                                       {'absent': True,
                                                                        'builds': ['fd210056',
                                                                                   '49c831f6',
                                                                                   'neutral-contract'],
                                                                        'in': ['pack-2026-11-04',
                                                                               'v2',
                                                                               'neutral']}],
                                                         'gates': [{'builds': ['2a6d82ec',
                                                                               'fd210056',
                                                                               '49c831f6',
                                                                               'neutral-contract'],
                                                                    'in': ['pack-2026-11-04',
                                                                           'v2',
                                                                           'neutral'],
                                                                    'value': []}],
                                                         'kind': [{'builds': ['2a6d82ec',
                                                                              'fd210056',
                                                                              '49c831f6',
                                                                              'neutral-contract'],
                                                                   'in': ['pack-2026-11-04', 'v2', 'neutral'],
                                                                   'value': 'procedure'}],
                                                         'mission': [{'builds': ['2a6d82ec'],
                                                                      'in': ['pack-2026-11-04'],
                                                                      'value': 'Check every claim against '
                                                                               'the graph and label it '
                                                                               'cited, assumed or unsourced. '
                                                                               'Never edit.'},
                                                                     {'absent': True,
                                                                      'builds': ['fd210056',
                                                                                 '49c831f6',
                                                                                 'neutral-contract'],
                                                                      'in': ['pack-2026-11-04',
                                                                             'v2',
                                                                             'neutral']}],
                                                         'never': [{'builds': ['2a6d82ec',
                                                                               'fd210056',
                                                                               '49c831f6',
                                                                               'neutral-contract'],
                                                                    'in': ['pack-2026-11-04',
                                                                           'v2',
                                                                           'neutral'],
                                                                    'value': ['edit any node or document',
                                                                              'escalate: return the work to '
                                                                              'its author instead']}],
                                                         'never_checks': [{'builds': ['2a6d82ec',
                                                                                      'fd210056',
                                                                                      '49c831f6',
                                                                                      'neutral-contract'],
                                                                           'in': ['pack-2026-11-04',
                                                                                  'v2',
                                                                                  'neutral'],
                                                                           'value': [{'actions': ['edit'],
                                                                                      'type': 'forbidden_actions'}]}],
                                                         'paths': [{'builds': ['2a6d82ec',
                                                                               'fd210056',
                                                                               '49c831f6',
                                                                               'neutral-contract'],
                                                                    'in': ['pack-2026-11-04',
                                                                           'v2',
                                                                           'neutral'],
                                                                    'value': []}],
                                                         'person_only': [{'builds': ['2a6d82ec',
                                                                                     'fd210056',
                                                                                     '49c831f6',
                                                                                     'neutral-contract'],
                                                                          'in': ['pack-2026-11-04',
                                                                                 'v2',
                                                                                 'neutral'],
                                                                          'value': []}],
                                                         'reads': [{'builds': ['2a6d82ec',
                                                                               'fd210056',
                                                                               '49c831f6',
                                                                               'neutral-contract'],
                                                                    'in': ['pack-2026-11-04',
                                                                           'v2',
                                                                           'neutral'],
                                                                    'value': []}],
                                                         'repos': [{'builds': ['2a6d82ec',
                                                                               'fd210056',
                                                                               '49c831f6',
                                                                               'neutral-contract'],
                                                                    'in': ['pack-2026-11-04',
                                                                           'v2',
                                                                           'neutral'],
                                                                    'value': []}],
                                                         'rung': [{'builds': ['2a6d82ec'],
                                                                   'in': ['pack-2026-11-04'],
                                                                   'value': 'cheapest'},
                                                                  {'absent': True,
                                                                   'builds': ['fd210056',
                                                                              '49c831f6',
                                                                              'neutral-contract'],
                                                                   'in': ['pack-2026-11-04',
                                                                          'v2',
                                                                          'neutral']}],
                                                         'starter': [{'absent': True,
                                                                      'builds': ['2a6d82ec'],
                                                                      'in': ['pack-2026-11-04']},
                                                                     {'builds': ['fd210056',
                                                                                 '49c831f6',
                                                                                 'neutral-contract'],
                                                                      'in': ['pack-2026-11-04',
                                                                             'v2',
                                                                             'neutral'],
                                                                      'value': True}],
                                                         'steps': [{'absent': True,
                                                                    'builds': ['2a6d82ec'],
                                                                    'in': ['pack-2026-11-04']},
                                                                   {'builds': ['fd210056'],
                                                                    'in': ['pack-2026-11-04'],
                                                                    'value': ['Read the result and the '
                                                                              'claims it makes, without the '
                                                                              "author's context.",
                                                                              'Check each claim with '
                                                                              'vinc_brief, which returns the '
                                                                              'excerpts and the evidence a '
                                                                              'claim rests on.',
                                                                              'Label each claim cited, '
                                                                              'assumed or unsourced; a '
                                                                              'relation without evidence is '
                                                                              'unsourced, not refused.',
                                                                              'Return the labelled result to '
                                                                              'its author; never edit it.']},
                                                                   {'builds': ['49c831f6',
                                                                               'neutral-contract'],
                                                                    'in': ['v2', 'neutral'],
                                                                    'value': ['Read the result and the '
                                                                              'claims it makes, without the '
                                                                              "author's context.",
                                                                              'Check each claim with '
                                                                              'vinc_brief, which returns the '
                                                                              'excerpts and the evidence a '
                                                                              'claim rests on.',
                                                                              'Label each claim cited, '
                                                                              'assumed or unsourced; a '
                                                                              'relation without evidence is '
                                                                              'unsourced, not refused.',
                                                                              'Return the labelled result to '
                                                                              'its author and hand the '
                                                                              'verdict to whoever writes the '
                                                                              'record; never edit it.']}],
                                                         'tier': [{'builds': ['2a6d82ec'],
                                                                   'in': ['pack-2026-11-04'],
                                                                   'value': 'verify'},
                                                                  {'absent': True,
                                                                   'builds': ['fd210056',
                                                                              '49c831f6',
                                                                              'neutral-contract'],
                                                                   'in': ['pack-2026-11-04',
                                                                          'v2',
                                                                          'neutral']}],
                                                         'tool_note': [{'builds': ['2a6d82ec'],
                                                                        'in': ['pack-2026-11-04'],
                                                                        'value': 'A relation without '
                                                                                 'evidence is labelled '
                                                                                 '[unsourced], not refused. '
                                                                                 'vinc_brief returns the '
                                                                                 'excerpts and the evidence '
                                                                                 'a claim rests on; a claim '
                                                                                 'with neither is reported '
                                                                                 'as assumed.'},
                                                                       {'absent': True,
                                                                        'builds': ['fd210056',
                                                                                   '49c831f6',
                                                                                   'neutral-contract'],
                                                                        'in': ['pack-2026-11-04',
                                                                               'v2',
                                                                               'neutral']}],
                                                         'writes_graph': [{'builds': ['2a6d82ec',
                                                                                      'fd210056',
                                                                                      '49c831f6',
                                                                                      'neutral-contract'],
                                                                           'in': ['pack-2026-11-04',
                                                                                  'v2',
                                                                                  'neutral'],
                                                                           'value': []}]},
                                               'tags': [{'builds': ['2a6d82ec',
                                                                    'fd210056',
                                                                    '49c831f6',
                                                                    'neutral-contract'],
                                                         'in': ['pack-2026-11-04', 'v2', 'neutral'],
                                                         'value': ['procedure', 'checker']}],
                                               'title': [{'builds': ['2a6d82ec',
                                                                     'fd210056',
                                                                     '49c831f6',
                                                                     'neutral-contract'],
                                                          'in': ['pack-2026-11-04', 'v2', 'neutral'],
                                                          'value': 'Review claims (Checker procedure)'}]}},
 'pack': {'domains': {'concept:agent-checker': 'agent',
                      'concept:agent-curator': 'agent',
                      'concept:agent-maker': 'agent',
                      'concept:procedure-curate-documents': 'agent',
                      'concept:procedure-keep-the-graph-honest': 'agent',
                      'concept:procedure-record-in-the-graph': 'agent',
                      'concept:procedure-research-from-measurement': 'agent',
                      'concept:procedure-review-claims': 'agent'},
          'edges': [{'evidence': 'Return route: failures return to the Maker that produced the work; the '
                                 'Checker never edits.',
                     'from': 'concept:agent-checker',
                     'to': 'concept:agent-maker',
                     'type': 'relates_to'},
                    {'evidence': 'Procedure of the agent: read by address when the task needs it.',
                     'from': 'concept:procedure-keep-the-graph-honest',
                     'to': 'concept:agent-curator',
                     'type': 'relates_to'},
                    {'evidence': 'Procedure of the agent: read by address when the task needs it.',
                     'from': 'concept:procedure-research-from-measurement',
                     'to': 'concept:agent-maker',
                     'type': 'relates_to'},
                    {'evidence': 'Procedure of the agent: read by address when the task needs it.',
                     'from': 'concept:procedure-curate-documents',
                     'to': 'concept:agent-curator',
                     'type': 'relates_to'},
                    {'evidence': 'Procedure of the agent: read by address when the task needs it.',
                     'from': 'concept:procedure-review-claims',
                     'to': 'concept:agent-checker',
                     'type': 'relates_to'},
                    {'evidence': 'Procedure of the agent: read by address when the task needs it.',
                     'from': 'concept:procedure-record-in-the-graph',
                     'to': 'concept:agent-curator',
                     'type': 'relates_to'}],
          'kind': 'share',
          'manifest': {'counts': {'concepts': 8, 'documents': 0, 'edges': 6, 'records': 0},
                       'created': '2026-11-27T00:00:00Z',
                       'note': 'Default Agents for every space: three agents and five procedures. The Maker '
                               "does the work in one loop, the Checker verifies it without the Maker's "
                               'context, and the Curator turns the record region of a report into graph '
                               'nodes that follow GRAPH.md. The know-how lives in procedures (record in the '
                               'graph, keep the graph honest, research from measurement, curate documents, '
                               'review claims); add a procedure, not an agent, when your space needs more. '
                               'Whoever writes to the graph, a role or a person, follows the procedure '
                               'record in the graph. Every node carries starter: true; remove or adapt them '
                               'freely. Fill reads, gates and paths with your own.',
                       'scope': {'depth': 0, 'domain': 'agent', 'seed': None, 'tags': ['agent']}},
          'order': ['concept:agent-maker',
                    'concept:agent-checker',
                    'concept:agent-curator',
                    'concept:procedure-keep-the-graph-honest',
                    'concept:procedure-research-from-measurement',
                    'concept:procedure-curate-documents',
                    'concept:procedure-review-claims',
                    'concept:procedure-record-in-the-graph'],
          'types': {'concept:agent-checker': 'concept',
                    'concept:agent-curator': 'concept',
                    'concept:agent-maker': 'concept',
                    'concept:procedure-curate-documents': 'concept',
                    'concept:procedure-keep-the-graph-honest': 'concept',
                    'concept:procedure-record-in-the-graph': 'concept',
                    'concept:procedure-research-from-measurement': 'concept',
                    'concept:procedure-review-claims': 'concept'},
          'vinc_pack': 1}}
