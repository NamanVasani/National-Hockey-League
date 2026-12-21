"""The "Tested on past games" sections: data endpoint and page wiring."""
import os
os.environ.setdefault('ICEEDGE_AUTO_LEARN', '0')
import app


def test_summary_has_measured_numbers():
    data = app.backtest_summary()
    goal, win = data['goal'], data['win']
    assert goal['held_out']['games'] > 1000 and 0 < goal['held_out']['exact_score'] < 0.2
    assert goal['examples'] and all(len(e['predicted']) == 2 for e in goal['examples'])
    assert win['model']['games'] > 1000 and 0.5 < win['model']['accuracy'] < 0.7
    assert 0.5 < win['home_win_rate'] < 0.6


def test_pages_load_script():
    assert '/backtest.js?v=3' in app.render_page('/goal-performance')
    assert '/backtest.js' not in app.render_page('/performance')
    assert '/backtest.js' not in app.render_page('/teams')
    assert '/backtest.js' not in app.render_page('/goal-prediction')


if __name__ == '__main__':
    test_summary_has_measured_numbers(); test_pages_load_script(); print('backtest section tests passed')
