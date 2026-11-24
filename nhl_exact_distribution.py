"""Correlated regulation goals and explicit overtime/shootout final-score mass."""
import numpy as np
from scipy.stats import poisson


def final_grid(rates, shared_fraction, shootout_given_tie, home_ot, home_so):
    rates=np.asarray(rates,dtype=float)
    parameters=np.asarray([shared_fraction,shootout_given_tie,home_ot,home_so],dtype=float)
    if (rates.shape!=(2,) or not np.isfinite(rates).all() or (rates<0).any() or rates.max()>100
            or not np.isfinite(parameters).all() or (parameters<0).any() or (parameters>1).any()
            or shared_fraction>=1):
        raise ValueError('Invalid correlated NHL rates or stage probabilities.')
    shared=float(shared_fraction*min(rates)); independent=np.maximum(rates-shared,0)
    upper=max(2,int(poisson.ppf(1-1e-12,max(float(rates.max()),1e-8)))); axis=np.arange(upper+2)
    mass=np.zeros((len(axis),len(axis)))
    home=poisson.pmf(axis,independent[0]); away=poisson.pmf(axis,independent[1]); common=poisson.pmf(axis,shared)
    for k in range(upper+1):
        size=upper-k+1
        mass[k:upper+1,k:upper+1] += common[k]*np.outer(home[:size],away[:size])
    omitted=float(poisson.sf(upper,rates).sum())
    if omitted>1e-8 or not mass.sum()>0:
        raise ValueError('Correlated integration tail is too large.')
    tie=np.diag(mass).copy(); np.fill_diagonal(mass,0)
    home_decider=(1-shootout_given_tie)*home_ot+shootout_given_tie*home_so
    for goals in range(upper+1):
        mass[goals+1,goals] += tie[goals]*home_decider
        mass[goals,goals+1] += tie[goals]*(1-home_decider)
    mass/=mass.sum()
    stages={'regulation':float(1-tie.sum()), 'overtime':float(tie.sum()*(1-shootout_given_tie)),
            'shootout':float(tie.sum()*shootout_given_tie),
            'home_win_in_overtime_given_overtime':float(home_ot),
            'home_win_in_shootout_given_shootout':float(home_so)}
    return axis,mass,omitted,stages


def exact_forecast(rates, parameters):
    axis,mass,omitted,stages=final_grid(rates,**parameters)
    i,j=np.unravel_index(mass.argmax(),mass.shape); score=[int(i),int(j)]
    marginals=(mass.sum(axis=1),mass.sum(axis=0))
    per_side=[float((abs(axis-point)*m).sum()) for point,m in zip(score,marginals)]
    from nhl_distribution import summarize_grid
    distribution=summarize_grid(axis,axis,mass,score,omitted,'bivariate_regulation_explicit_ot_so_v1')
    distribution['game_stages']=stages
    return {'score':score,'decision_policy':'maximum_joint_exact_probability_v1',
            'exact_match_probability':float(mass[i,j]),'expected_goal_error':float(np.mean(per_side)),
            'expected_goal_error_per_team':per_side,'expected_goal_error_unit':'goals per team under the model',
            'regulation_rates':list(map(float,rates)),'score_distribution':distribution}


def observed_probability(rates, parameters, actual):
    actual=np.asarray(actual)
    if actual.shape!=(2,) or (actual<0).any() or (actual!=np.floor(actual)).any() or actual[0]==actual[1]:
        raise ValueError('A verified NHL final must be a non-tied whole-goal pair.')
    _,mass,_,_=final_grid(rates,**parameters)
    return float(mass[tuple(actual.astype(int))]) if actual.max()<len(mass) else 0.
