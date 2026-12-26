// Auto-generated from core/preflop_ranges.json for offline PWA execution
window.PREFLOP_RANGES = {
  "metadata": {
    "strategy": "Exploitative Tight-Aggressive (TAG)",
    "positions": ["UTG", "MP", "CO", "BTN", "SB", "BB"],
    "profiles": {
      "standard": {
        "label": "Estándar (TAG equilibrado)",
        "open_size_bb": {
          "UTG": 2.5,
          "MP": 2.5,
          "CO": 2.5,
          "BTN": 2.5,
          "SB": 3.0,
          "BB": 3.5
        },
        "three_bet_mult_ip": 3.0,
        "three_bet_mult_oop": 3.8
      },
      "recreational": {
        "label": "Recreativa / Calling Station",
        "open_size_bb": {
          "UTG": 3.5,
          "MP": 3.5,
          "CO": 3.5,
          "BTN": 3.0,
          "SB": 3.5,
          "BB": 4.0
        },
        "three_bet_mult_ip": 3.5,
        "three_bet_mult_oop": 4.2
      }
    }
  },
  "ranges": {
    "6-max": {
      "standard": {
        "UTG": {
          "rfi": [
            "AA", "KK", "QQ", "JJ", "TT", "99", "88", "77", "66",
            "AKs", "AQs", "AJs", "ATs", "A5s", "A4s",
            "KQs", "KJs", "KTs", "QJs", "QTs", "JTs", "T9s", "98s",
            "AKo", "AQo", "AJo", "KQo"
          ],
          "call": [
            "JJ", "TT", "99", "88", "77",
            "AQs", "AJs", "KQs"
          ],
          "three_bet": [
            "AA", "KK", "QQ", "AKs", "AKo", "A5s"
          ]
        },
        "MP": {
          "rfi": [
            "AA", "KK", "QQ", "JJ", "TT", "99", "88", "77", "66", "55",
            "AKs", "AQs", "AJs", "ATs", "A9s", "A5s", "A4s", "A3s",
            "KQs", "KJs", "KTs", "K9s", "QJs", "QTs", "JTs", "J9s", "T9s", "98s", "87s", "76s",
            "AKo", "AQo", "AJo", "ATo", "KQo", "KJo"
          ],
          "call": [
            "JJ", "TT", "99", "88", "77", "66",
            "AQs", "AJs", "ATs", "KQs", "KJs", "QJs", "JTs"
          ],
          "three_bet": [
            "AA", "KK", "QQ", "AKs", "AQs", "AKo", "A5s", "A4s"
          ]
        },
        "CO": {
          "rfi": [
            "AA", "KK", "QQ", "JJ", "TT", "99", "88", "77", "66", "55", "44", "33", "22",
            "AKs", "AQs", "AJs", "ATs", "A9s", "A8s", "A7s", "A6s", "A5s", "A4s", "A3s", "A2s",
            "KQs", "KJs", "KTs", "K9s", "K8s", "QJs", "QTs", "Q9s", "JTs", "J9s", "T9s", "T8s",
            "98s", "97s", "87s", "76s", "65s", "54s",
            "AKo", "AQo", "AJo", "ATo", "A9o", "KQo", "KJo", "KTo", "QJo", "QTo", "JTo"
          ],
          "call": [
            "TT", "99", "88", "77", "66", "55",
            "AJs", "ATs", "KJs", "KTs", "QJs", "QTs", "JTs", "T9s", "98s",
            "AQo"
          ],
          "three_bet": [
            "AA", "KK", "QQ", "JJ",
            "AKs", "AQs", "A5s", "A4s", "KQs", "76s", "65s",
            "AKo"
          ]
        },
        "BTN": {
          "rfi": [
            "AA", "KK", "QQ", "JJ", "TT", "99", "88", "77", "66", "55", "44", "33", "22",
            "AKs", "AQs", "AJs", "ATs", "A9s", "A8s", "A7s", "A6s", "A5s", "A4s", "A3s", "A2s",
            "KQs", "KJs", "KTs", "K9s", "K8s", "K7s", "K6s", "K5s",
            "QJs", "QTs", "Q9s", "Q8s", "Q7s", "Q6s",
            "JTs", "J9s", "J8s", "J7s", "T9s", "T8s", "T7s",
            "98s", "97s", "96s", "87s", "86s", "76s", "75s", "65s", "64s", "54s", "53s", "43s",
            "AKo", "AQo", "AJo", "ATo", "A9o", "A8o", "A7o", "A5o",
            "KQo", "KJo", "KTo", "K9o", "QJo", "QTo", "Q9o", "JTo", "J9o", "T9o"
          ],
          "call": [
            "99", "88", "77", "66", "55", "44", "33", "22",
            "AJs", "ATs", "A9s", "A8s", "A7s", "A6s",
            "KJs", "KTs", "K9s", "QJs", "QTs", "Q9s", "JTs", "J9s", "T9s", "T8s",
            "98s", "87s", "76s", "65s", "54s",
            "AJo", "KQo"
          ],
          "three_bet": [
            "AA", "KK", "QQ", "JJ", "TT",
            "AKs", "AQs", "A5s", "A4s", "A3s", "A2s", "KQs", "87s", "76s",
            "AKo", "AQo"
          ]
        },
        "SB": {
          "rfi": [
            "AA", "KK", "QQ", "JJ", "TT", "99", "88", "77", "66", "55", "44", "33", "22",
            "AKs", "AQs", "AJs", "ATs", "A9s", "A8s", "A7s", "A6s", "A5s", "A4s", "A3s", "A2s",
            "KQs", "KJs", "KTs", "K9s", "K8s", "K7s", "K6s",
            "QJs", "QTs", "Q9s", "Q8s", "Q7s",
            "JTs", "J9s", "J8s", "T9s", "T8s", "98s", "97s", "87s", "86s", "76s", "65s", "54s",
            "AKo", "AQo", "AJo", "ATo", "A9o", "A8o", "A5o",
            "KQo", "KJo", "KTo", "K9o", "QJo", "QTo", "JTo", "T9o"
          ],
          "call": [
            "99", "88", "77", "66",
            "ATs", "KJs", "KTs", "QJs", "JTs"
          ],
          "three_bet": [
            "AA", "KK", "QQ", "JJ", "TT",
            "AKs", "AQs", "AJs", "A5s", "A4s", "A3s", "KQs", "QTs", "76s", "65s",
            "AKo", "AQo"
          ]
        },
        "BB": {
          "rfi": [
            "AA", "KK", "QQ", "JJ", "TT", "99", "88", "77",
            "AKs", "AQs", "AJs", "ATs", "A9s", "A5s",
            "KQs", "KJs", "KTs", "QJs", "QTs", "JTs",
            "AKo", "AQo", "AJo", "ATo", "KQo", "KJo"
          ],
          "call": [
            "99", "88", "77", "66", "55", "44", "33", "22",
            "AJs", "ATs", "A9s", "A8s", "A7s", "A6s", "A2s",
            "KJs", "KTs", "K9s", "K8s", "K7s", "K6s",
            "QJs", "QTs", "Q9s", "Q8s", "Q7s",
            "JTs", "J9s", "J8s", "T9s", "T8s", "98s", "97s", "87s", "86s", "75s",
            "AQo", "AJo", "ATo", "A9o", "KQo", "KJo", "KTo", "QJo", "QTo", "JTo", "T9o"
          ],
          "three_bet": [
            "AA", "KK", "QQ", "JJ", "TT",
            "AKs", "AQs", "A5s", "A4s", "A3s", "KQs", "76s", "65s", "54s",
            "AKo"
          ]
        }
      },
      "recreational": {
        "UTG": {
          "rfi": [
            "AA", "KK", "QQ", "JJ", "TT", "99", "88", "77", "66", "55", "44", "33", "22",
            "AKs", "AQs", "AJs", "ATs", "A9s", "A5s",
            "KQs", "KJs", "KTs", "QJs", "QTs", "JTs",
            "AKo", "AQo", "AJo", "KQo"
          ],
          "call": [
            "TT", "99", "88", "77", "66", "55", "44", "33", "22",
            "AJs", "ATs", "KQs", "KJs", "QJs", "JTs"
          ],
          "three_bet": [
            "AA", "KK", "QQ", "JJ", "AKs", "AQs", "AKo"
          ]
        },
        "MP": {
          "rfi": [
            "AA", "KK", "QQ", "JJ", "TT", "99", "88", "77", "66", "55", "44", "33", "22",
            "AKs", "AQs", "AJs", "ATs", "A9s", "A8s", "A7s", "A6s", "A5s", "A4s", "A3s", "A2s",
            "KQs", "KJs", "KTs", "K9s", "QJs", "QTs", "JTs", "T9s", "98s",
            "AKo", "AQo", "AJo", "ATo", "KQo", "KJo"
          ],
          "call": [
            "TT", "99", "88", "77", "66", "55", "44", "33", "22",
            "ATs", "A9s", "A5s", "A4s", "KJs", "KTs", "QJs", "QTs", "JTs", "T9s", "98s",
            "AJo", "KQo"
          ],
          "three_bet": [
            "AA", "KK", "QQ", "JJ", "AKs", "AQs", "AJs", "KQs", "AKo", "AQo"
          ]
        },
        "CO": {
          "rfi": [
            "AA", "KK", "QQ", "JJ", "TT", "99", "88", "77", "66", "55", "44", "33", "22",
            "AKs", "AQs", "AJs", "ATs", "A9s", "A8s", "A7s", "A6s", "A5s", "A4s", "A3s", "A2s",
            "KQs", "KJs", "KTs", "K9s", "QJs", "QTs", "Q9s", "JTs", "J9s", "T9s", "98s", "87s", "76s",
            "AKo", "AQo", "AJo", "ATo", "KQo", "KJo", "QJo"
          ],
          "call": [
            "99", "88", "77", "66", "55", "44", "33", "22",
            "ATs", "A9s", "A8s", "A7s", "A6s", "A5s", "A4s", "A3s", "A2s",
            "KJs", "KTs", "QJs", "QTs", "JTs", "T9s", "98s", "87s", "76s", "65s",
            "AJo", "ATo", "KQo", "KJo"
          ],
          "three_bet": [
            "AA", "KK", "QQ", "JJ", "TT",
            "AKs", "AQs", "AJs", "KQs",
            "AKo", "AQo"
          ]
        },
        "BTN": {
          "rfi": [
            "AA", "KK", "QQ", "JJ", "TT", "99", "88", "77", "66", "55", "44", "33", "22",
            "AKs", "AQs", "AJs", "ATs", "A9s", "A8s", "A7s", "A6s", "A5s", "A4s", "A3s", "A2s",
            "KQs", "KJs", "KTs", "K9s", "K8s", "K7s",
            "QJs", "QTs", "Q9s", "Q8s", "JTs", "J9s", "J8s", "T9s", "T8s",
            "98s", "87s", "76s", "65s", "54s",
            "AKo", "AQo", "AJo", "ATo", "A9o", "KQo", "KJo", "KTo", "QJo", "QTo", "JTo"
          ],
          "call": [
            "88", "77", "66", "55", "44", "33", "22",
            "ATs", "A9s", "A8s", "A7s", "A6s", "A5s", "A4s", "A3s", "A2s",
            "KJs", "KTs", "K9s", "QJs", "QTs", "Q9s", "JTs", "J9s", "T9s", "T8s",
            "98s", "87s", "76s", "65s", "54s",
            "ATo", "KQo", "KJo", "QJo"
          ],
          "three_bet": [
            "AA", "KK", "QQ", "JJ", "TT", "99",
            "AKs", "AQs", "AJs", "KQs",
            "AKo", "AQo", "AJo"
          ]
        },
        "SB": {
          "rfi": [
            "AA", "KK", "QQ", "JJ", "TT", "99", "88", "77", "66", "55", "44", "33", "22",
            "AKs", "AQs", "AJs", "ATs", "A9s", "A8s", "A7s", "A6s", "A5s", "A4s", "A3s", "A2s",
            "KQs", "KJs", "KTs", "K9s", "K8s", "QJs", "QTs", "Q9s", "JTs", "J9s", "T9s",
            "98s", "87s", "76s", "65s",
            "AKo", "AQo", "AJo", "ATo", "A9o", "KQo", "KJo", "KTo", "QJo", "JTo"
          ],
          "call": [
            "88", "77", "66", "55", "44", "33", "22",
            "ATs", "A9s", "A5s", "A4s", "KJs", "KTs", "QJs", "QTs", "JTs", "T9s", "98s", "87s",
            "AJo", "KQo"
          ],
          "three_bet": [
            "AA", "KK", "QQ", "JJ", "TT", "99",
            "AKs", "AQs", "AJs", "KQs",
            "AKo", "AQo"
          ]
        },
        "BB": {
          "rfi": [
            "AA", "KK", "QQ", "JJ", "TT", "99", "88",
            "AKs", "AQs", "AJs", "ATs", "KQs", "KJs", "QJs",
            "AKo", "AQo", "AJo", "KQo"
          ],
          "call": [
            "88", "77", "66", "55", "44", "33", "22",
            "ATs", "A9s", "A8s", "A7s", "A6s", "A5s", "A4s", "A3s", "A2s",
            "KJs", "KTs", "K9s", "K8s", "K7s",
            "QJs", "QTs", "Q9s", "Q8s",
            "JTs", "J9s", "J8s", "T9s", "T8s", "98s", "87s", "76s", "65s", "54s",
            "AJo", "ATo", "A9o", "KQo", "KJo", "KTo", "QJo", "QTo", "JTo"
          ],
          "three_bet": [
            "AA", "KK", "QQ", "JJ", "TT", "99",
            "AKs", "AQs", "AJs", "KQs",
            "AKo", "AQo"
          ]
        }
      }
    },
    "9-max": {
      "standard": {
        "UTG": {
          "rfi": [
            "AA", "KK", "QQ", "JJ", "TT", "99", "88", "77",
            "AKs", "AQs", "AJs", "ATs", "KQs", "KJs", "QJs",
            "AKo", "AQo"
          ],
          "call": [
            "JJ", "TT", "99", "88",
            "AQs", "KQs"
          ],
          "three_bet": [
            "AA", "KK", "QQ", "AKs", "AKo"
          ]
        },
        "MP": {
          "rfi": [
            "AA", "KK", "QQ", "JJ", "TT", "99", "88", "77", "66",
            "AKs", "AQs", "AJs", "ATs", "A9s", "A5s",
            "KQs", "KJs", "KTs", "QJs", "QTs", "JTs", "T9s",
            "AKo", "AQo", "AJo", "KQo"
          ],
          "call": [
            "JJ", "TT", "99", "88", "77",
            "AQs", "AJs", "KQs", "QJs", "JTs"
          ],
          "three_bet": [
            "AA", "KK", "QQ", "AKs", "AKo", "A5s"
          ]
        },
        "CO": {
          "rfi": [
            "AA", "KK", "QQ", "JJ", "TT", "99", "88", "77", "66", "55", "44", "33", "22",
            "AKs", "AQs", "AJs", "ATs", "A9s", "A8s", "A7s", "A6s", "A5s", "A4s", "A3s", "A2s",
            "KQs", "KJs", "KTs", "K9s", "QJs", "QTs", "Q9s", "JTs", "J9s", "T9s",
            "98s", "87s", "76s", "65s",
            "AKo", "AQo", "AJo", "ATo", "KQo", "KJo", "QJo"
          ],
          "call": [
            "TT", "99", "88", "77", "66", "55",
            "AJs", "ATs", "KJs", "KTs", "QJs", "JTs", "T9s", "98s",
            "AQo"
          ],
          "three_bet": [
            "AA", "KK", "QQ", "JJ",
            "AKs", "AQs", "A5s", "A4s", "KQs", "76s",
            "AKo"
          ]
        },
        "BTN": {
          "rfi": [
            "AA", "KK", "QQ", "JJ", "TT", "99", "88", "77", "66", "55", "44", "33", "22",
            "AKs", "AQs", "AJs", "ATs", "A9s", "A8s", "A7s", "A6s", "A5s", "A4s", "A3s", "A2s",
            "KQs", "KJs", "KTs", "K9s", "K8s", "K7s",
            "QJs", "QTs", "Q9s", "Q8s", "JTs", "J9s", "J8s", "T9s", "T8s",
            "98s", "97s", "87s", "86s", "76s", "65s", "54s",
            "AKo", "AQo", "AJo", "ATo", "A9o", "A8o", "A5o",
            "KQo", "KJo", "KTo", "QJo", "QTo", "JTo", "T9o"
          ],
          "call": [
            "99", "88", "77", "66", "55", "44", "33", "22",
            "AJs", "ATs", "A9s", "A8s",
            "KJs", "KTs", "QJs", "QTs", "JTs", "T9s", "98s", "87s", "76s", "65s",
            "AJo", "KQo"
          ],
          "three_bet": [
            "AA", "KK", "QQ", "JJ", "TT",
            "AKs", "AQs", "A5s", "A4s", "A3s", "KQs", "76s",
            "AKo", "AQo"
          ]
        },
        "SB": {
          "rfi": [
            "AA", "KK", "QQ", "JJ", "TT", "99", "88", "77", "66", "55", "44", "33", "22",
            "AKs", "AQs", "AJs", "ATs", "A9s", "A8s", "A7s", "A6s", "A5s", "A4s", "A3s", "A2s",
            "KQs", "KJs", "KTs", "K9s", "K8s", "QJs", "QTs", "Q9s", "JTs", "J9s", "T9s", "T8s",
            "98s", "87s", "76s", "65s", "54s",
            "AKo", "AQo", "AJo", "ATo", "A9o", "KQo", "KJo", "KTo", "QJo", "QTo", "JTo"
          ],
          "call": [
            "99", "88", "77", "66",
            "ATs", "KJs", "QJs", "JTs"
          ],
          "three_bet": [
            "AA", "KK", "QQ", "JJ", "TT",
            "AKs", "AQs", "AJs", "A5s", "A4s", "KQs", "76s",
            "AKo", "AQo"
          ]
        },
        "BB": {
          "rfi": [
            "AA", "KK", "QQ", "JJ", "TT", "99", "88",
            "AKs", "AQs", "AJs", "ATs", "KQs", "KJs", "QJs", "JTs",
            "AKo", "AQo", "AJo", "KQo"
          ],
          "call": [
            "99", "88", "77", "66", "55", "44", "33", "22",
            "AJs", "ATs", "A9s", "A8s", "A7s", "A6s", "A2s",
            "KJs", "KTs", "K9s", "K8s",
            "QJs", "QTs", "Q9s", "JTs", "J9s", "T9s", "T8s",
            "98s", "87s", "76s", "65s",
            "AQo", "AJo", "ATo", "KQo", "KJo", "QJo", "JTo"
          ],
          "three_bet": [
            "AA", "KK", "QQ", "JJ", "TT",
            "AKs", "AQs", "A5s", "A4s", "A3s", "KQs", "76s", "65s",
            "AKo"
          ]
        }
      },
      "recreational": {
        "UTG": {
          "rfi": [
            "AA", "KK", "QQ", "JJ", "TT", "99", "88", "77", "66", "55",
            "AKs", "AQs", "AJs", "ATs", "KQs", "KJs", "QJs", "JTs",
            "AKo", "AQo", "KQo"
          ],
          "call": [
            "TT", "99", "88", "77", "66", "55", "44", "33", "22",
            "AJs", "KQs", "QJs"
          ],
          "three_bet": [
            "AA", "KK", "QQ", "JJ", "AKs", "AKo"
          ]
        },
        "MP": {
          "rfi": [
            "AA", "KK", "QQ", "JJ", "TT", "99", "88", "77", "66", "55", "44", "33", "22",
            "AKs", "AQs", "AJs", "ATs", "A9s", "A5s", "A4s",
            "KQs", "KJs", "KTs", "QJs", "QTs", "JTs", "T9s",
            "AKo", "AQo", "AJo", "KQo"
          ],
          "call": [
            "TT", "99", "88", "77", "66", "55", "44", "33", "22",
            "AJs", "ATs", "KJs", "QJs", "JTs", "T9s",
            "AQo"
          ],
          "three_bet": [
            "AA", "KK", "QQ", "JJ", "AKs", "AQs", "AKo"
          ]
        },
        "CO": {
          "rfi": [
            "AA", "KK", "QQ", "JJ", "TT", "99", "88", "77", "66", "55", "44", "33", "22",
            "AKs", "AQs", "AJs", "ATs", "A9s", "A8s", "A7s", "A6s", "A5s", "A4s", "A3s", "A2s",
            "KQs", "KJs", "KTs", "K9s", "QJs", "QTs", "JTs", "T9s", "98s", "87s",
            "AKo", "AQo", "AJo", "ATo", "KQo", "KJo"
          ],
          "call": [
            "99", "88", "77", "66", "55", "44", "33", "22",
            "ATs", "A9s", "A8s", "A5s", "A4s", "A3s", "A2s",
            "KJs", "KTs", "QJs", "QTs", "JTs", "T9s", "98s", "87s", "76s",
            "AJo", "KQo"
          ],
          "three_bet": [
            "AA", "KK", "QQ", "JJ", "TT",
            "AKs", "AQs", "AJs", "KQs",
            "AKo", "AQo"
          ]
        },
        "BTN": {
          "rfi": [
            "AA", "KK", "QQ", "JJ", "TT", "99", "88", "77", "66", "55", "44", "33", "22",
            "AKs", "AQs", "AJs", "ATs", "A9s", "A8s", "A7s", "A6s", "A5s", "A4s", "A3s", "A2s",
            "KQs", "KJs", "KTs", "K9s", "K8s", "QJs", "QTs", "Q9s", "JTs", "J9s", "T9s",
            "98s", "87s", "76s", "65s", "54s",
            "AKo", "AQo", "AJo", "ATo", "A9o", "KQo", "KJo", "KTo", "QJo", "JTo"
          ],
          "call": [
            "88", "77", "66", "55", "44", "33", "22",
            "ATs", "A9s", "A8s", "A7s", "A6s", "A5s", "A4s", "A3s", "A2s",
            "KJs", "KTs", "K9s", "QJs", "QTs", "JTs", "J9s", "T9s", "98s", "87s", "76s", "65s",
            "ATo", "KQo", "KJo", "QJo"
          ],
          "three_bet": [
            "AA", "KK", "QQ", "JJ", "TT", "99",
            "AKs", "AQs", "AJs", "KQs",
            "AKo", "AQo", "AJo"
          ]
        },
        "SB": {
          "rfi": [
            "AA", "KK", "QQ", "JJ", "TT", "99", "88", "77", "66", "55", "44", "33", "22",
            "AKs", "AQs", "AJs", "ATs", "A9s", "A8s", "A7s", "A6s", "A5s", "A4s", "A3s", "A2s",
            "KQs", "KJs", "KTs", "K9s", "QJs", "QTs", "Q9s", "JTs", "J9s", "T9s", "98s", "87s", "76s",
            "AKo", "AQo", "AJo", "ATo", "KQo", "KJo", "QJo", "JTo"
          ],
          "call": [
            "88", "77", "66", "55", "44", "33", "22",
            "ATs", "A9s", "A5s", "KJs", "KTs", "QJs", "JTs", "T9s", "98s",
            "AJo", "KQo"
          ],
          "three_bet": [
            "AA", "KK", "QQ", "JJ", "TT", "99",
            "AKs", "AQs", "AJs", "KQs",
            "AKo", "AQo"
          ]
        },
        "BB": {
          "rfi": [
            "AA", "KK", "QQ", "JJ", "TT", "99",
            "AKs", "AQs", "AJs", "ATs", "KQs", "KJs", "QJs",
            "AKo", "AQo", "AJo", "KQo"
          ],
          "call": [
            "88", "77", "66", "55", "44", "33", "22",
            "ATs", "A9s", "A8s", "A7s", "A6s", "A5s", "A4s", "A3s", "A2s",
            "KJs", "KTs", "K9s", "K8s",
            "QJs", "QTs", "Q9s", "JTs", "J9s", "T9s", "T8s", "98s", "87s", "76s", "65s", "54s",
            "AJo", "ATo", "KQo", "KJo", "KTo", "QJo", "JTo"
          ],
          "three_bet": [
            "AA", "KK", "QQ", "JJ", "TT", "99",
            "AKs", "AQs", "AJs", "KQs",
            "AKo", "AQo"
          ]
        }
      }
    }
  }
};
