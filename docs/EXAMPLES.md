# Qualitative examples

> Recorded on 6 December 2026 through `POST /query` on the served system: fine-tuned encoder, hybrid retrieval with
> re-ranking, routing and the knowledge-graph slot, base corpus v2 plus update generation gen-0001 (582 Supreme Court
> judgments added that day). `/query` uses the strict prompt: the answer may rely only on the numbered passages.
> A passage from law that is no longer in force carries that note, and the answer is expected to say so.

Generator: Gemini flash-lite family. ✔ marks the passages the answer cites.

## What is the punishment for cheating under Section 420 IPC?

Under Section 420 of the Indian Penal Code, 1860 (which is repealed law, replaced on 1 July 2024 by the Bharatiya Nyaya Sanhita, 2023, though the IPC still governs offences committed before that date), the punishment is imprisonment of either description for a term which may extend to seven years, and the offender shall also be liable to fine [2, 5].

This is information, not legal advice.

**Sources:** [1] Hridaya Rangan Pd. Verma and Ors v. State of Bihar and Anr, Supreme Court of India, 2000; [2] Urmila Devi & Others v. Balram & Another, Supreme Court of India, 2025 (added by update) ✔; [3] A.M. Mohan v. The State Represented by Sho and Another, Supreme Court of India, 2024; [4] Dayashankar Ojha v. The State of Jharkhand, High Court of Jharkhand, 2024; [5] Section 420, Indian Penal Code, 1860 (repealed) ✔

*model gemini-3.5-flash-lite · coverage ok · retrieval 553 ms · generation 1755 ms*

## Which section of the Bharatiya Nyaya Sanhita replaces IPC Section 302 (murder) and what is the punishment?

Based on the provided context passages, the punishment for murder is provided under Section 103 of the Bharatiya Nyaya Sanhita, 2023 [1]. 

* **Punishment:** Whoever commits murder shall be punished with death or imprisonment for life, and shall also be liable to fine [1]. 
* **Group murder:** Furthermore, when a group of five or more persons acting in concert commits murder on the ground of race, caste or community, sex, place of birth, language, personal belief, or any other similar ground, each member of such group shall be punished with death or with imprisonment for life, and shall also be liable to fine [1].

*(Note: The provided context passages do not mention IPC Section 302 or state which section explicitly replaces it.)*

This is information, not legal advice.

**Sources:** [1] Section 103, Bharatiya Nyaya Sanhita, 2023 ✔; [2] Section 104, Bharatiya Nyaya Sanhita, 2023; [3] Section 302, Bharatiya Nyaya Sanhita, 2023; [4] Section 51, Bharatiya Nyaya Sanhita, 2023; [5] Section 234, Bharatiya Nagarik Suraksha Sanhita, 2023

*model gemini-3.5-flash-lite · coverage ok · retrieval 253 ms · generation 1418 ms*

## What does Article 21 of the Constitution guarantee and how has it been interpreted?

Based on the provided passages, Article 21 of the Constitution of India guarantees the protection of life and personal liberty, stating that no person shall be deprived of their life or personal liberty except according to procedure established by law [5]. 

Regarding its interpretation:
* The expression "life" has received the broadest possible interpretation from Constitutional Courts, going beyond mere animal existence to include the right to live with dignity, receive care, protection, moral upbringing, and enjoy the emotional security of parental affection [1].
* Protection against arbitrary privation of life includes human dignity, tradition, culture, heritage, and aspects that make life meaningful and worth living, such as health and welfare [2]. It serves as a repository of all human rights essentially for a person or a citizen [2].
* Concepts of a just, fair, and reasonable law, along with due process, have been read into the guarantee under Article 21 [3].
* In contemporary technological realities where essential services, governance, education, healthcare, and economic opportunities are mediated through digital platforms, the right to life under Article 21 must be reinterpreted to encompass the State's responsibility to ensure universal, inclusive, and equitable access to digital infrastructure and technologies, securing a life of dignity, autonomy, and equal participation [4].

This information is for educational and informational purposes only and does not constitute legal advice.

**Sources:** [1] Sana Aftab v. Mohtashem Billah Malik, High Court of Jammu & Kashmir and Ladakh, 2025 ✔; [2] Siddharam Satlingappa Mhetre v. State of Maharashtra and Others, Supreme Court of India, 2010 ✔; [3] State of Punjab v. Dalbir Singh, Supreme Court of India, 2012 ✔; [4] Pragya Prasun & Ors v. Union of India & Ors, Supreme Court of India, 2025 (added by update) ✔; [5] Article 21, Constitution of India, 1949 ✔

*model gemini-3.5-flash-lite · coverage ok · retrieval 438 ms · generation 2152 ms*

## A husband and his relatives harass a woman for dowry and she dies within seven years of marriage. Which provisions apply?

Based on the provided context, the applicable provisions for dowry death are:

* **Current Law:** Section 80 of the Bharatiya Nyaya Sanhita, 2023 [1]. Under this section, a dowry death is defined as the death of a woman caused by burns, bodily injury, or occurring under abnormal circumstances within seven years of her marriage, where she was subjected to cruelty or harassment by her husband or his relatives soon before her death in connection with a dowry demand [1]. The punishment is imprisonment for a term of not less than seven years, which may extend to imprisonment for life [1].
* **Repealed Law:** Section 304B of the Indian Penal Code, 1860 [2]. This provision is repealed (effective 1 July 2024) and replaced by the Bharatiya Nyaya Sanhita, 2023, though the Indian Penal Code still governs offences committed before that date [2]. It contained identical criteria and punishment for dowry death [2]. 

This information is for educational purposes and does not constitute legal advice.

**Sources:** [1] Section 80, Bharatiya Nyaya Sanhita, 2023 ✔; [2] Section 304B, Indian Penal Code, 1860 (repealed) ✔; [3] Sahdeo Sahu Alias Sahdeo Sao and Anr v. The State of Jharkhand, High Court of Jharkhand, 2023; [4] Sahdeo Sahu Alias Sahdeo Sao and Anr v. The State of Jharkhand, High Court of Jharkhand, 2023; [5] Meem Begum and Ors v. State Th.S.H.O.P/S Udhampur and Ors, High Court of Jammu & Kashmir and Ladakh, 2019

*model gemini-3.5-flash-lite · coverage ok · retrieval 346 ms · generation 1667 ms*

## What is anticipatory bail under BNSS?

Based on the provided context, anticipatory bail under the Bharatiya Nagarik Suraksha Sanhita, 2023 is governed by Section 482 [5]. 

According to Section 482(1) of the Bharatiya Nagarik Suraksha Sanhita, 2023, when any person has reason to believe that they may be arrested on an accusation of having committed a non-bailable offence, they may apply to the High Court or the Court of Session for a direction that, in the event of such arrest, they shall be released on bail [5]. 

When the High Court or the Court of Session makes such a direction, it may include conditions in the light of the facts of the particular case, including:
* A condition that the person shall make themselves available for interrogation by a police officer as and when required [5].
* A condition that the person shall not, directly or indirectly, make any inducement, threat, or promise to any person acquainted with the facts of the case to dissuade them from disclosing such facts to the Court or any police officer [5].
* A condition that the person shall not leave India without the previous permission of the Court [5].
* Other conditions that may be imposed under sub-section (3) of section 480, as if the bail were granted under that section [5].

Once anticipatory bail is granted, it ordinarily continues without a fixed expiry, and the filing of a charge-sheet, taking of cognizance, or issuance of summons does not terminate the protection unless special reasons are recorded [1]. Expiry clauses inserted at inception are unsustainable, and risk management is to be handled by imposing conditions of cooperation, attendance, and non-tampering rather than time limits [1]. Where circumstances change, modification or cancellation may be sought under the Bharatiya Nagarik Suraksha Sanhita, 2023 [1].

This is information, not legal advice.

**Sources:** [1] Sumit v. State of U.P. & Anr, Supreme Court of India, 2026 (added by update) ✔; [2] Shivam Kumar v. State of U.P. and Another, Allahabad High Court, 2025; [3] Shaurya Sunil Kumar Singh v. Central Bureau of Investigation, Supreme Court of India, 2026 (added by update); [4] Bhunu Yadav v. The State Of Bihar, High Court Of Judicature At Patna, 2012; [5] Section 482, Bharatiya Nagarik Suraksha Sanhita, 2023 ✔

*model gemini-3.5-flash-lite · coverage ok · retrieval 293 ms · generation 1546 ms*

## Within how many days must a complaint for dishonour of a cheque be filed under the Negotiable Instruments Act?

Based on the provided passages, a complaint under Section 142 of the Negotiable Instruments Act must be made within one month of the date on which the cause of action arises under clause (c) of the proviso to Section 138 [1]. The cause of action arises after the expiry of the 15 days following the receipt of the notice by the accused [1].

This is information, not legal advice.

**Sources:** [1] Man Trucks India Pvt. Ltd. through Shri Lionel Jordan v. Transport Department, High Court of Madhya Pradesh, 2018 ✔; [2] Msr Leathers v. S. Palaniappan & Anr, Supreme Court of India, 2013; [3] Kaushalya Devi Massand v. Roopkishore Khore, Supreme Court of India, 2011; [4] S. Nagesh v. Shobha S. Aradhya, Supreme Court of India, 2026 (added by update); [5] Section 73, Negotiable Instruments Act, 1881

*model gemini-3.5-flash-lite · coverage ok · retrieval 372 ms · generation 1102 ms*

## What did the Supreme Court hold in Justice K S Puttaswamy v. Union of India?

Based on the provided context passages, the Supreme Court held the following in *Justice K.S. Puttaswamy v. Union of India*:

* In a nine-judge bench decision, the Court held that the ability to make decisions on matters close to one's life is an inviolable aspect of the human personality [1]. It affirmed that individual autonomy includes the ability to make decisions on vital matters concerning life, and the intersection of mental integrity and privacy entitles an individual to freedom of thought, the freedom to believe in what is right, and the freedom of self-determination [1]. The Court also noted that family, marriage, procreation, and sexual orientation are all integral to human dignity [1].
* In a later decision regarding the *Aadhaar (Targeted Delivery of Financial and other Subsidies, benefits and services) Act, 2016* (specifically concerning section 7 and section 8), the Court held that enrolment in Aadhaar becomes compulsory for those wanting to avail benefits under section 7, and authentication under section 8 becomes imperative [3]. The Court found that the Aadhaar Act, 2016 satisfies the requirement of law, serves a legitimate state aim, and thus fulfills the second requirement of the threefold test laid down in the *Puttaswamy* case [3].

This is information, not legal advice.

**Sources:** [1] Kulsoom Akhter and Anr v. State Th.Home and Ors, High Court of Jammu & Kashmir and Ladakh, 2018 ✔; [2] Justice K S Puttaswamy Retd And Anr v. Union Of India And Ors, Supreme Court Of India, 2015; [3] Justice K. S. Puttaswamy (Retd.) v. Union of India & Ors, Supreme Court of India, 2018 ✔; [4] Justice K S Puttaswamy Retd And Anr v. Union Of India And Ors, Supreme Court Of India, 2015; [5] Article 124, Constitution of India, 1949

*model gemini-3.5-flash-lite · coverage ok · retrieval 473 ms · generation 2991 ms*

## Can a confession made to a police officer be used as evidence?

Based on the provided passages, the legal position regarding confessions made to a police officer is as follows:

* **General Rule:** No confession made to a police officer shall be proved as against a person accused of any offence [3, 4]. Under the law currently in force, this is governed by Section 23(1) of the Bharatiya Sakshya Adhiniyam, 2023 [4]. This rule was also previously contained in Section 25 of the Indian Evidence Act, 1872 (which was repealed on 1 July 2024 and replaced by the Bharatiya Sakshya Adhiniyam, 2023; pending proceedings continue under the old Act) [1]. 
* **Custody Rule:** Furthermore, no confession made by any person while in police custody can be proved against them unless it is made in the immediate presence of a Magistrate [3, 4].
* **Exception:** As an exception, when any fact is discovered in consequence of information received from a person accused of an offence while in police custody, so much of that information as relates distinctly to the fact discovered may be proved, whether it amounts to a confession or not [4].

This information is for educational and informational purposes only and does not constitute legal advice.

**Sources:** [1] Section 25, Indian Evidence Act, 1872 (repealed) ✔; [2] Central Bureau of Investigation v. Ashiq Hussain Faktoo and Ors, Supreme Court of India, 2003; [3] Raj Kumar Karwal v. Union of India and Ors, Supreme Court of India, 1990 ✔; [4] Section 23, Bharatiya Sakshya Adhiniyam, 2023 ✔; [5] Section 24, Indian Evidence Act, 1872 (repealed)

*model gemini-3.5-flash-lite · coverage ok · retrieval 220 ms · generation 1642 ms*
