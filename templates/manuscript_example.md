# Missing body mass index and the analysis of systolic blood pressure in a health survey

## Abstract

We examined how the estimated association between body mass index (BMI) and systolic blood pressure differed between a complete-case analysis and an analysis with imputed BMI. Among {{number:nhanes_mi_design_n}} adults with measured blood pressure, the age- and sex-adjusted slope after design-informed multiple imputation was {{number:nhanes_mi_design_estimate}} mmHg per kg/m² ({{number:confidence}} confidence interval {{number:nhanes_mi_design_lower}} to {{number:nhanes_mi_design_upper}}). The complete-case slope was {{number:nhanes_complete_case_estimate}} mmHg per kg/m². Both analyses excluded adults without a blood pressure measurement, so the comparison tells us little about selection due to missing blood pressure.

## Introduction

A health survey can lose participants from a regression for two different reasons. Some have a blood pressure measurement but no recorded body mass index (BMI). Others have no blood pressure measurement. Imputing BMI can bring the first group back into the analysis, while the second remains outside it.

Previous work has examined how the choice of survey design predictors in imputation affects subsequent inference {{cite:STATCAN_Reiter2006}}. We examined how the estimated BMI slope changed when adults with measured systolic blood pressure but missing BMI were included through imputation.

## Methods

We used public data from the National Health and Nutrition Examination Survey. We specified the survey design for examined participants with positive examination weights, retaining the masked strata and primary sampling units. We then restricted the domain to adults aged at least {{number:age}} years with an observed systolic blood pressure, defined as the mean of the available positive readings.

We fitted survey-weighted linear regressions of systolic blood pressure on BMI, age and recorded sex. We first restricted the fit to adults with observed BMI. In the second analysis, we imputed BMI using a model that included survey design information. We combined the coefficient estimates and design-based variances across {{number:imputations}} imputations and used finite degrees of freedom for the confidence interval.

## Results

Of {{number:nhanes_adult_examined}} examined adults, {{number:nhanes_sbp_missing_adults}} lacked a systolic blood pressure measurement. The analysis domain included {{number:nhanes_analysis_domain_n}} adults. Of these, {{number:nhanes_complete_case_n}} also had a recorded BMI.

After imputation, the analysis included {{number:nhanes_mi_design_n}} adults. The adjusted BMI slope was {{number:nhanes_mi_design_estimate}} mmHg per kg/m² ({{number:confidence}} confidence interval {{number:nhanes_mi_design_lower}} to {{number:nhanes_mi_design_upper}}). The complete-case estimate was {{number:nhanes_complete_case_estimate}} mmHg per kg/m² ({{number:confidence}} confidence interval {{number:nhanes_complete_case_lower}} to {{number:nhanes_complete_case_upper}}).

## Discussion

Imputing BMI brought additional adults into the regression with little change in the estimated slope. One possible explanation is that most adults in the blood pressure domain already had a recorded BMI. Yet both estimates could agree closely and still differ from the slope in the wider population.

The choice of predictors in survey imputation can matter for inference {{cite:STATCAN_Reiter2006}}. Comparing an imputed analysis with a complete-case analysis changes both the records included and the way missing BMI is handled. This comparison cannot isolate the contribution of the design predictors.

Neither analysis recovered information about the BMI slope among adults without measured blood pressure. If their association differed from that among participants with measurements, the direction of the resulting selection bias would remain uncertain. Agreement within the observed domain therefore cannot establish that the estimate applies to all examined adults.
