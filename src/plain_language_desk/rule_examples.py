"""Violation and fix examples for every rule in the shipped rule catalogs.

These examples are metadata for the catalog endpoint. They do not take part
in scoring, deduction or finding selection. Examples use the catalog's own
language (English, or German for DIN 8581).
"""

RULE_EXAMPLES = {'faa-plain-language': {'WS-01a': {'violation': 'The operator inspected the backup pump and checked the pressure '
                                                'gauge before the team started the transfer and confirmed that the '
                                                'line was ready.',
                                   'fix': 'The operator inspected the backup pump and checked the pressure gauge. '
                                          'The team then confirmed that the line was ready.'},
                        'WS-01b': {'violation': 'Before the team starts the pump, the operator checks the inlet '
                                                'valve, records the pressure on the main gauge, confirms the seal, '
                                                'starts the purge, watches the gauge for two minutes, checks the '
                                                'outlet valve, and signs the checklist before the shift supervisor '
                                                'leaves the room.',
                                   'fix': 'Before the team starts the pump, the operator checks the inlet valve and '
                                          'records the pressure on the main gauge. The operator then confirms the '
                                          'seal, starts the purge, watches the gauge for two minutes, and signs the '
                                          'checklist.'},
                        'WS-01c': {'violation': 'The operator must check the pressure; record the reading; confirm '
                                                'the valve is closed; and sign the shift sheet.',
                                   'fix': 'The operator must check the pressure. The operator must record the '
                                          'reading. The operator must confirm that the valve has no leaks and sign '
                                          'the shift sheet.'},
                        'WS-02': {'violation': 'The operator checks the inlet valve and records its pressure in the '
                                               'shift log. The operator then checks the outlet valve and writes down '
                                               'the pressure reading. The supervisor reviews the readings and '
                                               'confirms that both valves are safe to use. The team checks the pump '
                                               'seal and records any leak that appears during the test. The operator '
                                               'writes the time of each check and names the person who did the work. '
                                               'The team repeats these checks for the backup pump and signs the '
                                               'paper record. The supervisor compares the readings with the limits '
                                               'and reports any problem at once. The team files the signed record in '
                                               'the shift folder before it starts the next task. The operator also '
                                               'checks the pressure gauge and confirms that the needle stays in the '
                                               'green zone. The supervisor then reads the notes and asks for a '
                                               'second check if a value looks wrong. The team records the result of '
                                               'each check and confirms that the work area is clean.',
                                  'fix': 'The operator checks the inlet valve and records its pressure in the shift '
                                         'log. The operator then checks the outlet valve and writes down the '
                                         'pressure reading. The supervisor reviews the readings and confirms that '
                                         'both valves are safe to use. The team checks the pump seal and records any '
                                         'leak that appears during the test. The operator writes the time of each '
                                         'check and names the person who did the work. The team repeats these checks '
                                         'for the backup pump and signs the paper record.\n'
                                         '\n'
                                         'The supervisor compares the readings with the limits and reports any '
                                         'problem at once. The team files the signed record in the shift folder '
                                         'before it starts the next task. The operator also checks the pressure '
                                         'gauge and confirms that the needle stays in the green zone. The supervisor '
                                         'then reads the notes and asks for a second check if a value looks wrong. '
                                         'The team records the result of each check and confirms that the work area '
                                         'is clean.'},
                        'WS-03': {'violation': 'The valve was replaced by the operator.',
                                  'fix': 'The operator replaced the valve.',
                                  'keep': 'The leak was reported on Monday.'},
                        'WS-03b': {'violation': 'There is a spare valve in the cabinet.',
                                   'fix': 'The cabinet holds a spare valve.'},
                        'WS-04': {'violation': 'The operator shall record the result.',
                                  'fix': 'The operator must record the result.'},
                        'WS-05': {'violation': 'The team must complete the inspection prior to the shift change.',
                                  'fix': 'The team must complete the inspection before the shift change.'},
                        'WS-06': {'violation': 'The operator performs a review of the valve.',
                                  'fix': 'The operator reviews the valve.'},
                        'WS-07': {'violation': 'The team really checks every valve.',
                                  'fix': 'The team checks every valve.'},
                        'WS-08': {'violation': 'The FROB team updated the plan.',
                                  'fix': 'The Field Repair Operations Board (FROB) team updated the plan.'},
                        'WS-09': {'violation': '## Overview\n\nThe operator checks the valve.',
                                  'fix': '## Checking the valve\n\nThe operator checks the valve.',
                                  'keep': '## Checking the valve\n\nThe operator checks the valve.'}},
 'iso-24495': {'ISO-R1': {'violation': 'The operator inspected the backup pump and checked the pressure gauge before '
                                       'the team started the transfer and confirmed that the line was ready.',
                          'fix': 'The operator inspected the backup pump and checked the pressure gauge. The team '
                                 'then confirmed that the line was ready.'},
               'ISO-R2': {'violation': 'The valve was replaced by the operator.',
                          'fix': 'The operator replaced the valve.',
                          'keep': 'The leak was reported on Monday.'},
               'ISO-R3': {'violation': 'The team must complete the inspection prior to the shift change.',
                          'fix': 'The team must complete the inspection before the shift change.'},
               'ISO-R4': {'violation': 'The operator checks the inlet valve and records its pressure in the shift '
                                       'log. The operator then checks the outlet valve and writes down the pressure '
                                       'reading. The supervisor reviews the readings and confirms that both valves '
                                       'are safe to use. The team checks the pump seal and records any leak that '
                                       'appears during the test. The operator writes the time of each check and '
                                       'names the person who did the work. The team repeats these checks for the '
                                       'backup pump and signs the paper record. The supervisor compares the readings '
                                       'with the limits and reports any problem at once. The team files the signed '
                                       'record in the shift folder before it starts the next task. The operator also '
                                       'checks the pressure gauge and confirms that the needle stays in the green '
                                       'zone. The supervisor then reads the notes and asks for a second check if a '
                                       'value looks wrong. The team records the result of each check and confirms '
                                       'that the work area is clean.',
                          'fix': 'The operator checks the inlet valve and records its pressure in the shift log. The '
                                 'operator then checks the outlet valve and writes down the pressure reading. The '
                                 'supervisor reviews the readings and confirms that both valves are safe to use. The '
                                 'team checks the pump seal and records any leak that appears during the test. The '
                                 'operator writes the time of each check and names the person who did the work. The '
                                 'team repeats these checks for the backup pump and signs the paper record.\n'
                                 '\n'
                                 'The supervisor compares the readings with the limits and reports any problem at '
                                 'once. The team files the signed record in the shift folder before it starts the '
                                 'next task. The operator also checks the pressure gauge and confirms that the '
                                 'needle stays in the green zone. The supervisor then reads the notes and asks for a '
                                 'second check if a value looks wrong. The team records the result of each check and '
                                 'confirms that the work area is clean.'},
               'ISO-R5': {'violation': '## Overview\n\nThe operator checks the valve.',
                          'fix': '## Checking the valve\n\nThe operator checks the valve.',
                          'keep': '## Checking the valve\n\nThe operator checks the valve.'},
               'ISO-R6': {'violation': 'The team really checks every valve.', 'fix': 'The team checks every valve.'},
               'ISO-R7': {'violation': 'The FROB team updated the plan.',
                          'fix': 'The Field Repair Operations Board (FROB) team updated the plan.'}},
 'asd-ste100': {'STE-01': {'violation': 'The operator checked the inlet valve, recorded the pressure in the shift '
                                        'log, and confirmed that the backup pump was ready to start before the next '
                                        'shift began.',
                           'fix': 'The operator checked the inlet valve and recorded the pressure in the shift log. '
                                  'The operator confirmed that the backup pump was ready to start.'},
                'STE-02': {'violation': 'The operator checks the inlet valve; the operator records the pressure.',
                           'fix': 'The operator checks the inlet valve. The operator records the pressure.'},
                'STE-03': {'violation': 'The valve was replaced by the operator.',
                           'fix': 'The operator replaced the valve.',
                           'keep': 'The leak was reported on Monday.'},
                'STE-04': {'violation': 'The operator carries out the test on the pump.',
                           'fix': 'The operator tests the pump.'},
                'STE-05': {'violation': 'The operator performs a review of the pump.',
                           'fix': 'The operator reviews the pump.'},
                'STE-06': {'violation': 'The new pump is robust and powerful.',
                           'fix': 'The new pump moves 40 litres per minute.'},
                'STE-07': {'violation': 'The operator checks the inlet valve. The operator records the pressure. The '
                                        'operator checks the outlet valve. The operator records the temperature. The '
                                        'operator confirms the seal. The operator signs the checklist. The operator '
                                        'files the record.',
                           'fix': 'The operator checks the inlet valve and records the pressure. The operator checks '
                                  'the outlet valve and records the temperature. The operator confirms the seal, '
                                  'signs the checklist and files the record.'}},
 'din-8581': {'DIN-R1': {'violation': 'Der Operator prüft den Einlass, zeichnet den Druck auf der Hauptanzeige auf, '
                                      'bestätigt die Dichtung, startet die Spülung, beobachtet die Anzeige 2 Minuten '
                                      'lang, prüft das Auslassventil und unterschreibt die Checkliste vor dem '
                                      'Schichtwechsel.',
                         'fix': 'Der Operator prüft den Einlass und zeichnet den Druck auf. Er bestätigt die '
                                'Dichtung, startet die Spülung und beobachtet die Anzeige 2 Minuten lang. Dann prüft '
                                'er das Auslassventil und unterschreibt die Checkliste.'},
              'DIN-R2': {'violation': 'Der Operator prüft den Einlass; er zeichnet den Druck auf.',
                         'fix': 'Der Operator prüft den Einlass. Er zeichnet den Druck auf.'},
              'DIN-R3': {'violation': 'Der Operator prüft nicht den Einlass und ersetzt nicht das Ventil.',
                         'fix': 'Der Operator prüft den Einlass und ersetzt das Ventil.'},
              'DIN-R4': {'violation': 'Das Ventil wird vom Operator geprüft.',
                         'fix': 'Der Operator prüft das Ventil.',
                         'keep': 'Das Ventil wurde 2025 ersetzt.'},
              'DIN-R5': {'violation': 'Der Operator würde die Pumpe prüfen.', 'fix': 'Der Operator prüft die Pumpe.'},
              'DIN-R6': {'violation': 'Der Operator prüft z. B. die Pumpe.',
                         'fix': 'Der Operator prüft zum Beispiel die Pumpe.'},
              'DIN-R7': {'violation': 'Der Operator prüft zwei Ventile.', 'fix': 'Der Operator prüft 2 Ventile.'},
              'DIN-R8': {'violation': 'Der Operator will eine Prüfung durchführen.',
                         'fix': 'Der Operator prüft das Ventil.'},
              'DIN-R9': {'violation': '## Übersicht\n\nDer Operator prüft das Ventil.',
                         'fix': '## Ventilprüfung\n\nDer Operator prüft das Ventil.',
                         'keep': '## Ventilprüfung\n\nDer Operator prüft das Ventil.'}}}
