import pandas as pd
import numpy as np
from sklearn.linear_model import LogisticRegression
from sklearn.ensemble import GradientBoostingClassifier
from sklearn.preprocessing import StandardScaler
from sklearn.metrics import accuracy_score, roc_auc_score
import joblib

data = pd.read_csv('/home/claude/model_dataset_v2.csv')
data['date_time_GMT'] = pd.to_datetime(data['date_time_GMT'])
data = data.sort_values('date_time_GMT').reset_index(drop=True)

base_stats = ['goals','shots','hits','pim','powerPlayOpportunities','powerPlayGoals',
              'faceOffWinPercentage','giveaways','takeaways','blocked','won']
for s in base_stats:
    data[f'diff_{s}'] = data[f'home_roll_{s}'] - data[f'away_roll_{s}']
data['diff_season_win_pct'] = data['home_season_win_pct'] - data['away_season_win_pct']
data['diff_save_pct'] = data['home_roll_save_pct'] - data['away_roll_save_pct']
data['diff_even_save_pct'] = data['home_roll_even_save_pct'] - data['away_roll_even_save_pct']

feat_cols = ([f'home_roll_{c}' for c in base_stats] + [f'away_roll_{c}' for c in base_stats]
             + ['home_season_win_pct','away_season_win_pct','home_roll_save_pct','away_roll_save_pct',
                'home_roll_even_save_pct','away_roll_even_save_pct']
             + [f'diff_{s}' for s in base_stats]
             + ['diff_season_win_pct','diff_save_pct','diff_even_save_pct'])
y_col = 'home_win'

train_mask = data['season'] <= 20162017
test_mask = data['season'] > 20162017

X_train, y_train = data.loc[train_mask, feat_cols], data.loc[train_mask, y_col]
X_test, y_test = data.loc[test_mask, feat_cols], data.loc[test_mask, y_col]

print(f"Train games: {len(X_train)} | Test games: {len(X_test)} (unseen: 2017-18 to 2019-20)")
print(f"Baseline (always home): {y_test.mean():.3f}")

scaler = StandardScaler()
X_train_s = scaler.fit_transform(X_train)
X_test_s = scaler.transform(X_test)

lr = LogisticRegression(max_iter=1000, C=0.5)
lr.fit(X_train_s, y_train)
lr_acc = accuracy_score(y_test, lr.predict(X_test_s))
lr_auc = roc_auc_score(y_test, lr.predict_proba(X_test_s)[:,1])
print(f"\nLogistic Regression -> Accuracy: {lr_acc:.3f} | ROC-AUC: {lr_auc:.3f}")

gb = GradientBoostingClassifier(n_estimators=150, max_depth=3, learning_rate=0.05, random_state=42)
gb.fit(X_train, y_train)
gb_acc = accuracy_score(y_test, gb.predict(X_test))
gb_auc = roc_auc_score(y_test, gb.predict_proba(X_test)[:,1])
print(f"Gradient Boosting  -> Accuracy: {gb_acc:.3f} | ROC-AUC: {gb_auc:.3f}")

# feature importance from GB
importances = pd.Series(gb.feature_importances_, index=feat_cols).sort_values(ascending=False)
print("\nTop 8 most important features:")
print(importances.head(8))

best_model, best_name = (gb, 'gradient_boosting') if gb_acc >= lr_acc else (lr, 'logistic_regression')
print(f"\nBest model: {best_name} (v2, with goalie form)")

joblib.dump({'model': best_model, 'model_name': best_name, 'scaler': scaler if best_name=='logistic_regression' else None,
             'feat_cols': feat_cols, 'base_stats': base_stats}, '/home/claude/nhl_model_v2.joblib')
print("Saved nhl_model_v2.joblib")