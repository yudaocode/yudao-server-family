import { ApiProperty } from '@nestjs/swagger';

import { Field, notEmpty, notNull, validateDto } from '../../../framework/web/binding/dto.js';
import { bindNestedList, bindNestedObject } from '../../../framework/web/binding/request-body.js';
import type { DateTimeInput, JsonValue } from '../../../framework/web/json/json-decode.js';
import type { BaseDoFields, Demo03Course, Demo03Grade, Demo03Student } from './demo03.repository.js';

/** Demo03CourseDO 作请求体（erp 的子表接口）与嵌套成员（normal、inner 的 demo03Courses）：BaseDO 的字段也能传，写库前按各接口的规则清掉。 */
export class Demo03CourseDO {
  @Field('dateTime')
  createTime!: DateTimeInput | null;

  @Field('dateTime')
  updateTime!: DateTimeInput | null;

  @Field('string')
  creator!: string | null;

  @Field('string')
  updater!: string | null;

  @Field('boolean')
  deleted!: boolean | null;

  @Field('long')
  id!: bigint | null;

  @Field('long')
  studentId!: bigint | null;

  @Field('string')
  name!: string | null;

  @Field('integer')
  score!: number | null;
}

/** Demo03GradeDO 作请求体（erp 的子表接口）与嵌套成员（normal、inner 的 demo03Grade）。 */
export class Demo03GradeDO {
  @Field('dateTime')
  createTime!: DateTimeInput | null;

  @Field('dateTime')
  updateTime!: DateTimeInput | null;

  @Field('string')
  creator!: string | null;

  @Field('string')
  updater!: string | null;

  @Field('boolean')
  deleted!: boolean | null;

  @Field('long')
  id!: bigint | null;

  @Field('long')
  studentId!: bigint | null;

  @Field('string')
  name!: string | null;

  @Field('string')
  teacher!: string | null;
}

/** 学生本表字段（Demo03Student*SaveReqVO 共有的部分）。 */
export interface Demo03StudentFields {
  id: bigint | null;
  name: string | null;
  sex: number | null;
  birthday: DateTimeInput | null;
  description: string | null;
}

/** 校验注解与文案取自 Java Demo03StudentErpSaveReqVO（不带子表）。 */
export class Demo03StudentErpSaveReqVO implements Demo03StudentFields {
  @Field('long')
  id!: bigint | null;

  @Field('string', notEmpty('名字不能为空'))
  name!: string | null;

  @Field('integer', notNull('性别不能为空'))
  sex!: number | null;

  @Field('dateTime', notNull('出生日期不能为空'))
  birthday!: DateTimeInput | null;

  @Field('string', notEmpty('简介不能为空'))
  description!: string | null;
}

/**
 * Demo03StudentNormalSaveReqVO 与 Demo03StudentInnerSaveReqVO（字段相同）的原始请求体：子表是嵌套对象，由
 * {@link parseDemo03StudentSave} 逐层转换（类型错误带路径）。
 */
export class Demo03StudentSaveBody implements Demo03StudentFields {
  // 本表字段只转换类型、不在这里校验：Jackson 先把整个请求体（含嵌套的子表）读完，类型错误先于 Bean 校验报出，
  // 校验由 parseDemo03StudentSave 在子表转换之后执行
  @Field('long')
  id!: bigint | null;

  @Field('string')
  name!: string | null;

  @Field('integer')
  sex!: number | null;

  @Field('dateTime')
  birthday!: DateTimeInput | null;

  @Field('string')
  description!: string | null;

  @ApiProperty({ type: Demo03CourseDO, isArray: true })
  @Field('any')
  demo03Courses!: JsonValue | null;

  @ApiProperty({ type: Demo03GradeDO })
  @Field('any')
  demo03Grade!: JsonValue | null;
}

/** 转换后的 SaveReqVO：demo03Courses 为 null、含 null 成员时，Java 在子表处理处 NPE（系统异常），由 service 按顺序处理。 */
export interface Demo03StudentSaveReqVO extends Demo03StudentFields {
  demo03Courses: Array<Demo03CourseDO | null> | null;
  demo03Grade: Demo03GradeDO | null;
}

/**
 * 嵌套对象按同样的规则转换（类型错误先报），再校验本表字段（Java 的子表字段没有 @Valid，不校验）。
 */
export function parseDemo03StudentSave(body: Demo03StudentSaveBody): Demo03StudentSaveReqVO {
  const demo03Courses = body.demo03Courses === null ? null : bindNestedList(body.demo03Courses, Demo03CourseDO, 'demo03Courses');
  const demo03Grade = body.demo03Grade === null ? null : bindNestedObject(body.demo03Grade, Demo03GradeDO, 'demo03Grade');
  const fields = Object.assign(new Demo03StudentErpSaveReqVO(), {
    id: body.id,
    name: body.name,
    sex: body.sex,
    birthday: body.birthday,
    description: body.description,
  });
  validateDto(fields);
  return { id: body.id, name: body.name, sex: body.sex, birthday: body.birthday, description: body.description, demo03Courses, demo03Grade };
}

/** Demo03Student*RespVO（字段顺序同 Java）。 */
export interface Demo03StudentRespVO {
  id: bigint;
  name: string;
  sex: number;
  birthday: Date;
  description: string;
  createTime: Date;
}

export function demo03StudentResp(row: Demo03Student): Demo03StudentRespVO {
  return {
    id: row.id,
    name: row.name,
    sex: row.sex,
    birthday: row.birthday,
    description: row.description,
    createTime: row.createTime,
  };
}

/** 课程、班级 DO 的响应：BaseDO 的字段在前，与 Jackson 对子类先序列化父类字段的顺序一致。 */
function baseFields(row: BaseDoFields): BaseDoFields {
  return { createTime: row.createTime, updateTime: row.updateTime, creator: row.creator, updater: row.updater, deleted: row.deleted };
}

export function demo03CourseResp(row: Demo03Course): Demo03Course {
  return { ...baseFields(row), id: row.id, studentId: row.studentId, name: row.name, score: row.score };
}

export function demo03GradeResp(row: Demo03Grade): Demo03Grade {
  return { ...baseFields(row), id: row.id, studentId: row.studentId, name: row.name, teacher: row.teacher };
}
